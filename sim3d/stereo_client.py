"""Local agent client. Example: python -m sim3d.stereo_client '{"window":"corner"}'"""
import json
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8771"


def _request(path, body=None):
    data = None if body is None else json.dumps(body, allow_nan=False).encode()
    req = Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=15) as r:
            return json.load(r)
    except HTTPError as e:
        raise RuntimeError(f"Unity API {e.code}: {e.read().decode()}") from e


def submit(**params):
    return _request("/v1/sequences", params)


def status(job_id):
    return _request("/v1/sequences/" + job_id)


def sequence(*, timeout=3600, **params):
    """Return the ready local paths or raise. Timing out does not cancel the job."""
    deadline = time.monotonic() + timeout
    job = submit(**params)
    while job["status"] in ("queued", "running"):
        if time.monotonic() >= deadline:
            raise TimeoutError(job["url"])
        time.sleep(1)
        job = status(job["id"])
    if job["status"] != "done":
        raise RuntimeError(job)
    return job


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(sequence(**json.loads(sys.argv[1])), ensure_ascii=False, indent=2))
