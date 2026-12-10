import os

import requests

def test_api():
    token = os.environ["VRITAN_DEV_TEST_TOKEN"]
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Patient-Profile-ID": "26"
    }
    
    url = "http://127.0.0.1:8000/patient/dashboard-summary"
    print(f"GET {url}")
    response = requests.get(url, headers=headers)
    
    print("Status Code:", response.status_code)

if __name__ == "__main__":
    test_api()
