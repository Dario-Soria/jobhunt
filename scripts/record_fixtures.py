"""Graba respuestas reales (recortadas) de cada fuente en tests/fixtures/sources/ para tests sin red.

Uso: .venv\\Scripts\\python scripts\\record_fixtures.py
"""
from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sources"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) jobhunt/0.1 (fixture recorder)"}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    c = httpx.Client(headers=UA, timeout=40, follow_redirects=True)

    gh = c.get("https://boards-api.greenhouse.io/v1/boards/koreaiinc/jobs?content=true").json()
    gh["jobs"] = gh["jobs"][:4]
    (OUT / "greenhouse_koreaiinc.json").write_text(json.dumps(gh), encoding="utf-8")

    lv = c.get("https://api.lever.co/v0/postings/netomi?mode=json").json()[:4]
    (OUT / "lever_netomi.json").write_text(json.dumps(lv), encoding="utf-8")

    ab = c.get("https://api.ashbyhq.com/posting-api/job-board/vapi?includeCompensation=true").json()
    ab["jobs"] = ab["jobs"][:4]
    (OUT / "ashby_vapi.json").write_text(json.dumps(ab), encoding="utf-8")

    search = c.get("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=12").json()
    (OUT / "hn_search.json").write_text(json.dumps(search), encoding="utf-8")
    tid = next(h["objectID"] for h in search["hits"] if h["title"].startswith("Ask HN: Who is hiring?"))
    item = c.get(f"https://hn.algolia.com/api/v1/items/{tid}").json()
    item["children"] = [ch for ch in item["children"] if ch.get("text")][:15]
    (OUT / "hn_item.json").write_text(json.dumps(item), encoding="utf-8")

    gob = c.get('https://www.getonbrd.com/api/v0/search/jobs?query=forward%20deployed%20engineer&per_page=5&expand=["company"]').json()
    (OUT / "getonbrd.json").write_text(json.dumps(gob), encoding="utf-8")

    him = c.get("https://himalayas.app/jobs/api/search?q=solutions%20engineer&limit=5").json()
    (OUT / "himalayas.json").write_text(json.dumps(him), encoding="utf-8")

    rok = c.get("https://remoteok.com/api").json()[:6]
    (OUT / "remoteok.json").write_text(json.dumps(rok), encoding="utf-8")

    rss = c.get("https://weworkremotely.com/remote-jobs.rss").text
    root = ET.fromstring(rss.encode("utf-8"))
    channel = root.find("channel")
    for it in channel.findall("item")[5:]:
        channel.remove(it)
    (OUT / "wwr.rss").write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")

    page = c.get("https://www.ycombinator.com/jobs/role/sales/remote").text
    data = json.loads(html.unescape(re.search(r'data-page="([^"]+)"', page).group(1)))
    data["props"]["jobPostings"] = data["props"]["jobPostings"][:4]
    (OUT / "yc_sales.html").write_text(f'<html><body><div data-page="{html.escape(json.dumps(data), quote=True)}"></div></body></html>', encoding="utf-8")

    page = c.get("https://jobs.drivecapital.com/jobs?q=solutions%20engineer").text
    nd = json.loads(re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', page, re.S).group(1))
    st = nd["props"]["pageProps"]["initialState"]
    st["jobs"]["found"] = st["jobs"]["found"][:4]
    slim = {"props": {"pageProps": {"initialState": {"jobs": st["jobs"]}}}}
    (OUT / "getro_drive.html").write_text(f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(slim)}</script></body></html>', encoding="utf-8")
    print("fixtures grabados en", OUT)


if __name__ == "__main__":
    main()
