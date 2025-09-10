

import time, datetime
import requests
import json
import importlib

current_time = datetime.datetime.now().strftime('%Y%m%d%H%M%S')

def db_connector(db_name):
    pass
    # return with_connection_

def sqlconnect():
    pass

source_dict = {
    "source_id":151,
    "scrapping_method_name":"government_sources.bis_doc_spider"
}

try:
    try:
        instance_response = requests.get("http://***.***.***.***")
        instance_id = instance_response.content.decode("utf-8")
    except:
        instance_id = None
    
    try:
        response = requests.get("http://***.***.***.***")
    except:
        response = None

    if (not response) or (not response.ok):
        data = b'{"source_id":[151], "scrapping_method_name":"government_sources.bis_doc_spider"}'

    else:
        data = response.content

    data = json.loads(data)
    for source_id in data["source_id"]:
        try:
            print(source_id)
            
            scrapping_script = importlib.import_module('src.scrapping_scripts.' + source_dict["scrapping_method_name"])
            print(f"Scraper started running") #logger
            res = scrapping_script.run(source_dict)

        except Exception as e:
            print(str(e))
            pass

        finally:
            try:
                pass
            except:
                pass      
    
except Exception as e:
    print(str(e))

finally:
    pass

