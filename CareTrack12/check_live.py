import argparse
import json
from urllib.parse import urlencode
from urllib.request import urlopen

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=8602)
args = parser.parse_args()
base = f"http://127.0.0.1:{args.port}"
with urlopen(base + "/api/questions", timeout=30) as response:
    menu = json.load(response)["questions"]
if [(q["number"], q["qid"]) for q in menu] != [(i, f"Q{i+6}") for i in range(1,13)]:
    raise SystemExit("The server is not running the 12-question edition.")
for q in menu:
    url = base + "/api/clinic-query?" + urlencode({"qid": q["qid"]})
    with urlopen(url, timeout=120) as response:
        result = json.load(response)
    print(f'{q["number"]:2} · {q["qid"]}: {result["row_count"]} rows', flush=True)
