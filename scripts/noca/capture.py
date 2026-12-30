import base64
import json
from pathlib import Path
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

context = ssl.create_default_context(cafile="server.crt")
headers = {"Authorization": f"Bearer {Path('token').read_text().strip()}"}

def read(path):
    with urlopen(Request("https://127.0.0.1:8000" + path, headers=headers), context=context, timeout=6) as response:
        return response.read()

def objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)

for attempt in range(20):
    try:
        schema = json.loads(read("/openapi.json"))
        break
    except URLError:
        if attempt == 19:
            raise
        time.sleep(2)

print("NOCA_SCHEMA", [(p.get("name"), p.get("required")) for p in schema["paths"]["/screenshot/"]["get"].get("parameters", [])], flush=True)

candidates = [("/screenshot/screen", ("display_id", "id"), "display_id"), ("/accessibility/roots", ("root_id",), "root_id")]
queries = []
for route, keys, query_name in candidates:
    try:
        value = json.loads(read(route))
    except HTTPError as error:
        print("NOCA_DISCOVERY", route, error.code, error.read().decode()[:900], flush=True)
        continue
    for obj in objects(value):
        entry = next((obj[key] for key in keys if key in obj), None)
        if isinstance(entry, (str, int)) and not isinstance(entry, bool):
            query = {query_name: entry}
            if query not in queries:
                queries.append(query)

for query in [{}, *queries, {"display_id": 0}, {"display_id": 1}]:
    try:
        raw = read("/screenshot/?" + urlencode(query))
    except HTTPError as error:
        print("NOCA_CAPTURE", query, error.code, error.read().decode()[:950], flush=True)
        continue
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        Path("screenshot.png").write_bytes(raw)
        break
    payload = json.loads(raw)
    image = None
    for obj in objects(payload):
        for value in obj.values():
            if isinstance(value, str) and value.startswith("iVBORw0KGgo"):
                image = base64.b64decode(value)
                break
        if image:
            break
        if isinstance(obj.get("artifact_id"), str):
            image = read("/artifacts/" + quote(obj["artifact_id"], safe=""))
            break
    if image and image.startswith(b"\x89PNG\r\n\x1a\n"):
        Path("screenshot.png").write_bytes(image)
        break
    print("NOCA_CAPTURE_FIELDS", [list(obj) for obj in objects(payload)][:12], flush=True)
else:
    raise RuntimeError("The controller did not return a PNG")
