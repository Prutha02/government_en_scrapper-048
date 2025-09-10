import requests
import random
import time
from typing import Optional, Dict, Any
import os
import ssl
import warnings
from requests.packages.urllib3.exceptions import InsecureRequestWarning
from dotenv import load_dotenv

# Suppress only the specific InsecureRequestWarning
warnings.simplefilter('ignore', InsecureRequestWarning)

class ProxyRetryHelper:
    def __init__(self, logger):
        """Initialize the proxy retry helper with environment configuration"""
        load_dotenv()
        self.logger = logger  # This can be either ScrapperLogger or standard Logger
        
        # Load retry configurations
        self.direct_max_retries = int(os.getenv('DIRECT_MAX_RETRIES', 2))
        self.bright_data_max_retries = int(os.getenv('BRIGHT_DATA_MAX_RETRIES', 3))
        self.zenrows_max_retries = int(os.getenv('ZENROWS_MAX_RETRIES', 3))
        
        # Load Bright Data configuration
        self.bright_data_username = os.getenv('BRIGHT_DATA_USERNAME')
        self.bright_data_password = os.getenv('BRIGHT_DATA_PASSWORD')
        self.bright_data_host = os.getenv('BRIGHT_DATA_HOST')
        self.bright_data_port = os.getenv('BRIGHT_DATA_PORT')
        
        # Load ZenRows configuration
        self.zenrows_api_key = os.getenv('ZENROWS_API_KEY')
        
        # Proxy service order (can be configured)
        self.proxy_order = {
            'direct': 1,     # Try direct request first
            'zenrows': 2,    # Then try zenrows
            'bright_data': 3 # Then try bright data
        }

        # Available countries for ZenRows premium proxy
        self.proxy_countries = ['us', 'gb', 'de', 'fr', 'es', 'it', 'nl', 'jp', 'ca', 'au']
        
        # Construct Bright Data proxy URL if all required fields are available
        if all([self.bright_data_username, self.bright_data_password, self.bright_data_host, self.bright_data_port]):
            bright_data_proxy = f"http://{self.bright_data_username}:{self.bright_data_password}@{self.bright_data_host}:{self.bright_data_port}"
            
            # Set up proxy configurations
            self.bright_data_proxies = {
                'http': bright_data_proxy,
                'https': bright_data_proxy
            }
        else:
            self._log_warning("Bright Data proxy configuration incomplete. Bright Data proxy will be skipped.")
            self.bright_data_proxies = None
            # Remove Bright Data from proxy order if not configured
            if 'bright_data' in self.proxy_order:
                del self.proxy_order['bright_data']
        
        # Check ZenRows configuration
        if not self.zenrows_api_key:
            self._log_warning("ZenRows API key not configured. ZenRows proxy will be skipped.")
            # Remove ZenRows from proxy order if not configured
            if 'zenrows' in self.proxy_order:
                del self.proxy_order['zenrows']
        
        # Common headers with rotating User-Agents
        self.user_agents = [
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/92.0.4515.107 Safari/537.36',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.1.2 Safari/605.1.15',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.164 Safari/537.36 Edg/91.0.864.71',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:89.0) Gecko/20100101 Firefox/89.0'
        ]
        
        # Initialize session with default headers
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': random.choice(self.user_agents),
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1'
        })
        
        self._log_info(f"ProxyRetryHelper initialized with proxy order: {self.proxy_order}")

    def _log_info(self, message):
        """Wrapper for logging that works with both ScrapperLogger and standard logger"""
        if hasattr(self.logger, 'info') and callable(self.logger.info):
            self.logger.info(message)
    
    def _log_warning(self, message):
        """Wrapper for logging warnings that works with both ScrapperLogger and standard logger"""
        if hasattr(self.logger, 'warning') and callable(self.logger.warning):
            self.logger.warning(message)
    
    def _log_error(self, message):
        """Wrapper for logging errors that works with both ScrapperLogger and standard logger"""
        if hasattr(self.logger, 'error') and callable(self.logger.error):
            self.logger.error(message)

    def _get_random_delay(self) -> float:
        """Generate a random delay between 5 to 10 seconds"""
        return random.uniform(5.0, 10.0)
    
    def _rotate_user_agent(self):
        """Rotate the User-Agent for the next request"""
        self.session.headers.update({
            'User-Agent': random.choice(self.user_agents)
        })

    def set_proxy_order(self, order: Dict[str, int]):
        """Set the order of proxy services to try"""
        self.proxy_order = order
        self._log_info(f"Proxy order updated to: {self.proxy_order}")

    def fetch_with_retries(self, url: str) -> Optional[str]:
        """
        Fetch URL content with retries using multiple proxy services
        Returns the page content if successful, None if all retries fail
        """
        self._log_info(f"Starting fetch process for URL: {url}")
        
        # Sort proxy services by priority
        sorted_proxies = sorted(self.proxy_order.items(), key=lambda x: x[1])
        
        for proxy_name, _ in sorted_proxies:
            self._log_info(f"Starting fetch attempt with {proxy_name}")
            
            content = None
            if proxy_name == 'direct':
                content = self._try_direct_request(url)
            elif proxy_name == 'zenrows' and self.zenrows_api_key:
                content = self._try_zenrows(url)
            elif proxy_name == 'bright_data' and self.bright_data_proxies:
                content = self._try_bright_data(url)
                
            if content:
                self._log_info(f"Successfully fetched content with {proxy_name}")
                return content
                
            # Random delay before switching to next service
            if proxy_name != sorted_proxies[-1][0]:  # If not the last service
                delay = self._get_random_delay()
                self._log_warning(f"{proxy_name} failed, waiting {delay:.2f} seconds before switching to next method")
                time.sleep(delay)
            
        self._log_error(f"All request methods failed for URL: {url}")
        return None

    def _try_direct_request(self, url: str) -> Optional[str]:
        """Try fetching with direct request (no proxy)"""
        for attempt in range(self.direct_max_retries):
            try:
                # Rotate User-Agent for each attempt
                self._rotate_user_agent()
                
                self._log_warning(f"Attempting direct request (attempt {attempt + 1}/{self.direct_max_retries})")
                
                response = self.session.get(
                    url,
                    timeout=30,
                    verify=False  # Disable SSL verification
                )
                response.raise_for_status()

                if response.status_code == 404:
                    self._log_info(f"Direct request: Resource not found (404) for URL: {url}")
                    return None
                           
                if response.status_code == 200:
                    self._log_info("Direct request successful")
                    return response.text
                else:
                    raise Exception(f"Unexpected status code: {response.status_code}")
                
            except requests.exceptions.RequestException as e:
                self._log_warning(f"Direct request attempt {attempt + 1} failed: {str(e)}")
                if attempt < self.direct_max_retries - 1:
                    delay = self._get_random_delay()
                    self._log_warning(f"Waiting {delay:.2f} seconds before next direct request retry")
                    time.sleep(delay)
                    
        self._log_error("All direct request attempts failed")
        return None

    def _try_bright_data(self, url: str) -> Optional[str]:
        """Try fetching with Bright Data proxy"""
        if not self.bright_data_proxies:
            self._log_error("Bright Data proxy not configured properly")
            return None
            
        for attempt in range(self.bright_data_max_retries):
            try:
                # Rotate User-Agent for each attempt
                self._rotate_user_agent()
                
                self._log_warning(f"Attempting Bright Data proxy (attempt {attempt + 1}/{self.bright_data_max_retries})")
                
                response = self.session.get(
                    url,
                    proxies=self.bright_data_proxies,
                    verify=False,  # Disable SSL verification
                    timeout=30
                )
                response.raise_for_status()

                if response.status_code == 404:
                    self._log_info(f"Bright Data: Resource not found (404) for URL: {url}")
                    return None
                           
                if response.status_code == 200:
                    self._log_info("Bright Data proxy request successful")
                    return response.text
                else:
                    raise Exception(f"Unexpected status code: {response.status_code}")
                
            except requests.exceptions.RequestException as e:
                self._log_warning(f"Bright Data proxy attempt {attempt + 1} failed: {str(e)}")
                if attempt < self.bright_data_max_retries - 1:
                    delay = self._get_random_delay()
                    self._log_warning(f"Waiting {delay:.2f} seconds before next Bright Data retry")
                    time.sleep(delay)
                    
        self._log_error("All Bright Data proxy attempts failed")
        return None

    def _try_zenrows(self, url: str) -> Optional[str]:
        """Try fetching with ZenRows proxy with different parameter combinations"""
        if not self.zenrows_api_key:
            self._log_error("ZenRows API key not configured")
            return None
            
        # Base params configuration
        base_params = {
            'url': url,
            'apikey': self.zenrows_api_key
        }
        
        # Different parameter combinations to try
        param_combinations = [
            {},  # Default parameters
            {'js_render': 'true'},  # With JavaScript rendering
            {'premium_proxy': 'true', 'proxy_country': random.choice(self.proxy_countries)},  # With premium proxy
            {'js_render': 'true', 'premium_proxy': 'true', 'proxy_country': random.choice(self.proxy_countries)}  # Both options
        ]
        
        for attempt in range(self.zenrows_max_retries):
            # For each retry, we'll try a different parameter combination
            combination_index = attempt % len(param_combinations)
            params = {**base_params, **param_combinations[combination_index]}
            
            try:
                # Rotate User-Agent for each attempt
                self._rotate_user_agent()
                
                options_str = ", ".join([f"{k}={v}" for k, v in param_combinations[combination_index].items()])
                self._log_warning(f"Attempting ZenRows proxy (attempt {attempt + 1}/{self.zenrows_max_retries}) with options: {options_str or 'default'}")
                
                response = self.session.get(
                    'https://api.zenrows.com/v1/',
                    params=params,
                    timeout=30
                )
                response.raise_for_status()
                
                if response.status_code == 404:
                    self._log_info(f"ZenRows: Resource not found (404) for URL: {url}")
                    return None
                
                if response.status_code == 200:
                    self._log_info("ZenRows proxy request successful")
                    return response.text
                else:
                    raise Exception(f"Unexpected status code: {response.status_code}")
                
            except requests.exceptions.RequestException as e:
                self._log_warning(f"ZenRows proxy attempt {attempt + 1} failed: {str(e)}")
                if attempt < self.zenrows_max_retries - 1:
                    delay = self._get_random_delay()
                    self._log_warning(f"Waiting {delay:.2f} seconds before next ZenRows retry")
                    time.sleep(delay)
                    
        self._log_error("All ZenRows proxy attempts failed")
        return None 