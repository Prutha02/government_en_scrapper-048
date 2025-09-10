import os
import pdfplumber
import regex
import scrapy
import pandas as pd
import traceback
from datetime import datetime
from parsel import Selector
from src.helpers_scrapy.scrap_logger import ScrapperLogger
from src.helpers_scrapy.global_helpers import update_scraping_status_on_success, update_scraping_status_on_failure, upload_to_s3_and_update_db
from src.helpers_scrapy.proxy_retry_helper import ProxyRetryHelper
from scrapy.http import TextResponse
import re

# Create a single global logger instance
logger = ScrapperLogger(script_name="mha_spider", source="www_mha_gov")
# settings for scrapy
settings = {
                'BOT_NAME': 'watchlist_scrapper',
                'ROBOTSTXT_OBEY': False,
                'CONCURRENT_REQUESTS': 1,
                'DOWNLOAD_DELAY': 3,
                'COOKIES_ENABLED': True,
                'USER_AGENT': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            }


class DataSpiderSpider(scrapy.Spider):
    name = "mha_gov_spider"
    source_name = "www_mha_gov"
    source_id = None
    
    def __init__(self, source_dict=None, *args, **kwargs):
        try:
            super(DataSpiderSpider, self).__init__(*args, **kwargs)
            
            # Set source_id from source_dict
            if source_dict and "source_id" in source_dict:
                self.source_id = source_dict.get("source_id")
            
            # Set source_description if available
            self.source_description = source_dict.get("source_description", "MHA Government Source") if source_dict else "MHA Government Source"
            
            # Use the global logger
            logger.info(f"Initializing {self.name} spider for {self.source_name}", 
                        source_description=self.source_description)
            
            # Initialize proxy retry helper
            self.proxy_helper = ProxyRetryHelper(logger)
            
            # Initialize the data frame to store results
            self.data_df = None
            
            # Output file path
            self.output_file_path = None
            
            # Source information for S3 upload
            self.source_dict = source_dict
            
            # Error tracking
            self.error_message = None
            self.success = True
        except Exception as e:
            logger.error("CRITICAL ERROR during initialization", 
                      error_details=str(e), 
                      traceback=traceback.format_exc())
            
            # Mark as failed with error message
            self.success = False
            self.error_message = f"Initialization error: {str(e)}"
            raise
        
    def start_requests(self):
        try:
            req_url = 'https://www.mha.gov.in/en/divisionofmha/counter-terrorism-and-counter-radicalization-division/Banned-Organizations'
            logger.info(f"Starting data extraction process", 
                       url=req_url, 
                       source=self.source_name,
                       source_description=self.source_description)
            
            # Make sure proxy_helper was initialized
            if not hasattr(self, 'proxy_helper') or self.proxy_helper is None:
                error_message = "proxy_helper is not initialized properly"
                logger.error(error_message)
                self.success = False
                self.error_message = error_message
                return
            
            # Get the HTML content using our proxy retry helper
            logger.info(f"Fetching initial content with proxy retry helper", url=req_url)
            
            try:
                html_content = self.proxy_helper.fetch_with_retries(req_url)
            except Exception as proxy_error:
                error_message = f"Error during proxy fetch: {str(proxy_error)}"
                logger.error(error_message, 
                          error_details=str(proxy_error), 
                          traceback=traceback.format_exc())
                self.success = False
                self.error_message = error_message
                return
            
            if html_content:
                # Create a TextResponse object to parse the HTML
                response = TextResponse(url=req_url, body=html_content, encoding='utf-8')
                logger.info(f"Successfully retrieved content, proceeding to parse", content_length=len(html_content))
                # Yield the parsed result as a Request object with the parse method as callback
                yield scrapy.Request(url=req_url, callback=self.parse, dont_filter=True, 
                                    meta={'response_object': response})
            else:
                error_message = f"Failed to retrieve data from {req_url} after all retry attempts"
                logger.error(error_message, url=req_url)
                self.success = False
                self.error_message = error_message
                # Return an empty list for proper iteration
                return []
        except Exception as e:
            error_message = f"Critical error in start_requests: {str(e)}"
            logger.error(error_message, 
                                    error_details=str(e), 
                                    traceback=traceback.format_exc())
            self.success = False
            self.error_message = error_message
            # Return an empty list for proper iteration
            return []

    def parse(self, response, **kwargs):
        try:
            logger.info(f"Starting parsing process", url=response.url)

            # Initialize spider-wide data list
            if not hasattr(self, 'data'):
                self.data = []

            # Use pre-fetched response if available
            if 'response_object' in response.meta:
                response = response.meta['response_object']
                logger.info("Using pre-fetched response from meta")

            sel = Selector(response.text)
            pdf_urls = sel.xpath('//span[contains(@class,"application-pdf")]/a/@href').getall()

            pdf_headers = {
                "accept": "application/pdf",
                "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                "referer": "https://www.mha.gov.in/",
            }

            if pdf_urls:
                pdf_url = pdf_urls[1]
                full_url = "https://www.mha.gov.in" + pdf_url
                filename = os.path.basename(pdf_url)

                yield scrapy.Request(
                    url=full_url,
                    callback=self.save_pdf,
                    meta={"filename": filename},
                    headers=pdf_headers,
                    dont_filter=True
                )
            else:
                logger.warning(f"No PDF found on the page: {response.url}")
                self.success = False
                self.error_message = "No PDF URLs found"

        except Exception as e:
            error_message = f"Unexpected critical error in parse method: {str(e)}"
            logger.error(error_message,
                         error_details=str(e),
                         traceback=traceback.format_exc())
            self.success = False
            self.error_message = error_message

    def normalize_text(self,text: str) -> str:
        """Normalize whitespace and fix spacing issues like A b -> Ab."""
        text = re.sub(r'\s+', ' ', text).strip()
        return re.sub(r'\b([A-Za-z])\s+([a-z])', r'\1\2', text)

    def split_segments(self,text: str) -> list:
        """Split text into segments by roman numeral markers, then handle J&K special case."""
        segments = re.split(r'\(\s*[ivxlcdm]+\)\s*', text, flags=re.IGNORECASE)
        new_segments = []

        for seg in segments:
            seg = seg.strip(' .–')
            if not seg:
                continue

            # Special case: Jammu and Kashmir
            if "jammu and kashmir" in seg.lower():
                parts = [p.strip() for p in seg.split(",") if p.strip()]
                new_segments.extend(parts)
            else:
                new_segments.append(seg)

        return new_segments

    def split_popular_front(self,segment: str) -> list:
        """Special case: Popular Front of India — split but merge single-word tails like Kerala."""
        raw_parts = [p.strip() for p in segment.split(",") if p.strip()]
        merged_parts = []

        for part in raw_parts:
            if len(part.split()) == 1 and merged_parts:  # single word => append to previous
                merged_parts[-1] += ", " + part
            else:
                merged_parts.append(part)

        return merged_parts

    def extract_aliases(self,text: str) -> list:
        """Extract aliases inside () or [] with rules for uppercase, CamelCase, etc."""
        matches = re.findall(r'\(([^)]+)\)|\[([^\]]+)\]', text)
        return [
            alias for group in matches for alias in group if alias and (
                    re.match(r'^[A-Z][A-Z0-9 .()-]{1,20}$', alias) or
                    re.match(r'^[A-Z][a-z]+$', alias) or
                    re.match(r'^[A-Z][a-z]+[A-Z][A-Za-z0-9]*$', alias)  # CamelCase like CorCom
            )
        ]

    def clean_name(self,text: str) -> str:
        print("text:::::", text)
        """Clean organization name while keeping descriptive factions but removing aliases."""
        # Remove short acronyms inside parentheses e.g., (SIMI), (XYZ), (JeI)
        text = re.sub(r'\(([A-Z][A-Za-z0-9.-]{0,14})\)', '', text)
        # Remove square brackets but keep inside
        text = re.sub(r'\[[^\]]+\]', '', text)

        # Collapse spaces
        text = re.sub(r'\s+', ' ', text).strip()
        # Remove trailing "and"
        text = re.sub(r'\band\b\s*$', '', text, flags=re.IGNORECASE)
        return text.strip()

    def extract_pdf_tables(self, pdf_filename: str):
        logger.info(f"Opening PDF file for extraction: {pdf_filename}")
        all_tables = []

        try:
            with pdfplumber.open(pdf_filename) as pdf:
                for page_no, page in enumerate(pdf.pages, start=1):
                    tables = page.extract_tables()
                    for i, table in enumerate(tables):
                        df = pd.DataFrame(table)
                        all_tables.append(df)

            if not all_tables:
                logger.warning("No tables found in PDF")
                return

            df = pd.concat(all_tables, ignore_index=True)
            df.columns = ['S No.', 'Name of Terrorist Organization']
            df = df.drop(index=0).reset_index(drop=True)
            df['Name of Terrorist Organization'] = df['Name of Terrorist Organization'].apply(self.normalize_text)

            # Save raw PDF data
            input_dir = f"input_files/{self.name}/"
            os.makedirs(input_dir, exist_ok=True)
            timestamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
            self.input_file_path = f"{input_dir}/{self.source_name}_{timestamp}.xlsx"
            df.to_excel(self.input_file_path, index=False)
            logger.info(f"Raw PDF data saved to Excel: {self.input_file_path}")

            # --- Final cleaning ---
            df['Name of Terrorist Organization'] = df['Name of Terrorist Organization'].apply(self.normalize_text)

            desc_keywords = ["and all its", "including its", "all its", "their", "its", "manifestations",
                             "front organizations"]

            new_rows = []
            for _, row in df.iterrows():
                full_text = self.normalize_text(row['Name of Terrorist Organization'])

                if not re.match(r'Four factions of Jammu and Kashmir Peoples League\s*\(JKPL\),\s*namely:', full_text,
                                flags=re.IGNORECASE):
                    clean_text = re.sub(r'^.*?namely\s*[-–—:]*\s*', '', full_text, flags=re.IGNORECASE)
                else:
                    clean_text = full_text

                segments = self.split_segments(clean_text)

                for segment in segments:
                    desc_match = re.search(r'\b(?:' + '|'.join(re.escape(k) for k in desc_keywords) + r')\b[\s\S]*$',
                                           segment, re.IGNORECASE)
                    description = segment.strip() if desc_match else ''
                    name_only = segment[:desc_match.start()].strip() if desc_match else segment.strip()

                    # Handle Popular Front of India
                    if "Popular Front of India" in segment:
                        split_parts = self.split_popular_front(segment)
                    else:
                        split_parts = [name_only]

                    for part in split_parts:
                        aliases = self.extract_aliases(part)
                        cleaned_name = self.clean_name(part)

                        row_data = {
                            'Name of Terrorist Organization': cleaned_name,
                            'description': description
                        }
                        for i, alias in enumerate(aliases[:3], start=1):
                            row_data[f'alias_{i}'] = alias.strip()

                        new_rows.append(row_data)
            # ---------- Finalize Result ----------
            result_df = pd.DataFrame(new_rows)

            ordered_cols = ['Name of Terrorist Organization'] + \
                           [col for col in result_df.columns if col.startswith('alias_')] + \
                           ['description']
            result_df = result_df[ordered_cols]

            # Clean aliases formatting
            for col in result_df.columns:
                if col.startswith("alias_"):
                    result_df[col] = result_df[col].str.replace(r'^\((.*?)\)$', r'\1', regex=True)

            # Normalize name
            result_df['Name of Terrorist Organization'] = (
                result_df['Name of Terrorist Organization']
                .str.replace('/', '', regex=False)
                .str.strip()
            )

            # Add metadata
            result_df.insert(0, 'sr_no', range(1, len(result_df) + 1))
            result_df.insert(1, 'source_url',
                             'https://www.mha.gov.in/en/divisionofmha/counter-terrorism-and-counter-radicalization-division/Banned-Organizations')

            # Rename columns
            result_df.columns = ["sr_no", "source_url", "name", "alias_1", "alias_2", "additional_information"]

            return result_df

        except Exception as e:
            logger.error(f"Exception occurred while extracting PDF tables: {e}", exc_info=True)
            self.success = False
            self.error_message = f"PDF extraction error: {str(e)}"

    def save_pdf(self, response):
        """Save the downloaded PDF file and append data to spider's data list"""
        try:
            base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
            pdf_folder = os.path.join(base_dir, "PDF")
            os.makedirs(pdf_folder, exist_ok=True)

            filename = response.meta.get("filename", "downloaded.pdf")
            pdf_filename = os.path.join(pdf_folder, filename)

            # Save PDF locally
            with open(pdf_filename, "wb") as f:
                f.write(response.body)

            logger.info(f"PDF saved successfully: {pdf_filename}")

            # Extract tables from PDF
            result_df = self.extract_pdf_tables(pdf_filename)
            logger.info(f"Rows extracted: {len(result_df)}")

            # Append rows to spider's data list
            if not hasattr(self, 'data') or self.data is None:
                self.data = []

            # Convert DataFrame rows to dicts and append
            self.data.extend(result_df.to_dict(orient='records'))

            # Update spider's data_df for consistency
            self.data_df = pd.DataFrame(self.data)

            # Also, optionally save combined data to Excel immediately
            self._process_save_data(self.data)

        except Exception as e:
            logger.error(f"Error saving PDF: {e}", exc_info=True)
            self.success = False
            self.error_message = str(e)

    def closed(self, reason):
        """
        Method called when spider closes, ideal place to update status and upload to S3
        """
        # Get record count
        row_count = 0
        if hasattr(self, 'data_df') and isinstance(self.data_df, pd.DataFrame) and not self.data_df.empty:
            row_count = len(self.data_df)
        
        # Update the status based on success flag
        if hasattr(self, 'success') and self.success:
            logger.info(f"Spider closed successfully, updating status with {row_count} records",
                       source_id=self.source_id,
                       source_description=self.source_description)
            
            # First update the scraping status
            update_scraping_status_on_success(self.source_id, row_count)
            
            # Then upload to S3 if a file was generated
            if hasattr(self, 'output_file_path') and self.output_file_path:
                logger.info(f"Uploading results to S3", 
                          file_path=self.output_file_path,
                          source_id=self.source_id,
                          source_description=self.source_description)
                upload_to_s3_and_update_db(self.output_file_path, self.source_dict, logger)
            else:
                logger.warning("No output_files file path available, skipping S3 upload",
                             source_id=self.source_id,
                             source_description=self.source_description)
        else:
            error_msg = self.error_message if hasattr(self, 'error_message') and self.error_message else f"Spider closed with reason: {reason}"
            logger.warning(f"Spider closed with errors, updating failure status: {error_msg}",
                          source_id=self.source_id,
                          source_description=self.source_description if hasattr(self, 'source_description') else "unknown")
            # Use json_serialize for source_dict if needed
            print(error_msg)
            update_scraping_status_on_failure(self.source_id, error_msg, row_count)

    def _process_save_data(self, data):
        """Process and save the extracted data to Excel"""
        try:
            # Convert data to DataFrame
            logger.info(f"Converting {len(data)} records to DataFrame")
            self.data_df = pd.DataFrame(data)
            
            # Create output_files directory if it doesn't exist
            output_dir = f"output_files/{self.name}/"
            os.makedirs(output_dir, exist_ok=True)
            
            # Save to Excel with current date and time
            timestamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
            self.output_file_path = f"{output_dir}/{self.source_name}_{timestamp}.xlsx"
            
            # Save to Excel
            self.data_df.to_excel(self.output_file_path, index=False)
            
            # Log using json_serialize for any potential datetime objects
            logger.info(f"Data successfully saved", 
                                file_path=self.output_file_path, 
                                record_count=len(self.data_df),
                                columns=list(self.data_df.columns),
                                timestamp=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                                
        except Exception as e:
            logger.error(f"Error saving data to Excel", 
                                error_details=str(e),
                                traceback=traceback.format_exc())
            raise

def run(source_dict=None):
    """
    Run the spider with the given source dictionary.
    This function can be called from other scripts.
    
    Args:
        source_dict: Dictionary containing source information
    
    Returns:
        True if the spider ran successfully, False otherwise
    """
    
    try:
        # Extract source ID from the source_dict
        source_id = source_dict.get("source_id")
        source_description = source_dict.get("source_description", "BIS Doc Government Source")

        # If source_dict contains datetime objects, ensure they're properly serialized
        logger.info("Starting spider execution", 
                    source_id=source_id, 
                    source_description=source_description)
        
        try:
            # Try the CrawlerProcess approach first
            from scrapy.crawler import CrawlerProcess
            
            # Start a process to run the spider
            process = CrawlerProcess(settings)
            
            # Add the spider to the process with the source_dict
            process.crawl(DataSpiderSpider, source_dict=source_dict)
            
            # Run the process (which blocks until the crawl is finished)
            process.start()
            
        except Exception as crawler_error:
            logger.warning(f"CrawlerProcess approach failed: {str(crawler_error)}. Trying fallback method.", 
                        error_details=str(crawler_error))
            
            # Fallback to manual spider execution
            spider = DataSpiderSpider(source_dict=source_dict)
            
            # Manually execute the spider's methods
            try:
                # Get requests from start_requests
                requests = list(spider.start_requests() or [])
                
                if requests:
                    for request in requests:
                        # Process each request manually
                        response = None
                        if 'response_object' in request.meta:
                            response = request.meta['response_object']
                            
                            # Call parse method with the response
                            list(spider.parse(response) or [])
                else:
                    logger.warning("No requests generated from start_requests")
                
                # Manually call the closed method
                spider.closed(reason="finished")
                
            except Exception as manual_error:
                error_message = f"Error in manual spider execution: {str(manual_error)}"
                logger.error(error_message, 
                            error_details=str(manual_error),
                            traceback=traceback.format_exc())
                raise
        
        logger.info("Spider execution completed successfully")
        return True
    except Exception as e:
        error_message = f"Critical error running spider: {str(e)}"
        logger.error(error_message, 
                    error_details=str(e), 
                    traceback=traceback.format_exc(),
                    source_id=source_id,
                    source_description=source_description)
        
        # Manual status update in case the spider's closed method wasn't called
        update_scraping_status_on_failure(source_id, error_message, 0)
        return False
        
# For backwards compatibility, still allow direct execution
if __name__ == '__main__':
    hardcoded_source_dict = {
        "source_id": "ACT-B2-048",
        "id": "010",
        "source_name": "www_mha_gov",
        "source_description": "MHA Government Source",
        "count": 0
    }
    run(hardcoded_source_dict) 