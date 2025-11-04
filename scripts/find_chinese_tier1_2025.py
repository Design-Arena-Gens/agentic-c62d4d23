#!/usr/bin/env python3
"""
Fetches Liquipedia Dota 2 Tier 1 tournaments for 2025 and extracts Chinese players
who appeared on the participant lists.

The script relies on the r.jina.ai proxy to reach Liquipedia without being blocked.
It compiles a JSON report with player participation details.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple


BASE_PROXY = "https://r.jina.ai/https://liquipedia.net/dota2"
USER_AGENT = "ResearchBot/1.0 (contact: research@example.com)"


TARGET_TOURNAMENTS = [
    "DreamLeague/Season_25",
    "ESL_One/Raleigh/2025",
    "DreamLeague/Season_26",
    "FISSURE/PLAYGROUND/2",
    "BLAST/Slam/4",
]
TARGET_YEAR = "2025"
CHINESE_TEAM_NAMES = {
    "Xtreme Gaming",
    "Yakult Brothers",
    "G2.iG",
    "LGD Gaming",
    "Azure Ray",
    "Team Aster",
    "Team Zero",
    "Team Bright",
    "Invictus Gaming",
    "Team Disillusion",
    "Randoms (China)",
    "Vici Gaming",
    "Team Tidebound",
}


@dataclass
class PlayerEntry:
    name: str
    link: Optional[str]
    teams: Set[str] = field(default_factory=set)
    tournaments: Set[str] = field(default_factory=set)
    country: Optional[str] = None


def fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req) as resp:
        data = resp.read().decode("utf-8", "ignore")
    marker = "Markdown Content:\n"
    idx = data.find(marker)
    return data[idx + len(marker):] if idx != -1 else data


def fetch_json(params: Dict[str, str]) -> dict:
    query = urllib.parse.urlencode(params)
    url = f"{BASE_PROXY}/api.php?{query}"
    text = fetch_text(url)
    json_start = text.find("{")
    if json_start == -1:
        raise ValueError("No JSON payload found")
    return json.loads(text[json_start:])


def fetch_raw_page(title: str) -> str:
    encoded = urllib.parse.quote(title, safe="/:")
    url = f"{BASE_PROXY}/index.php?title={encoded}&action=raw"
    return fetch_text(url)


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def parse_date_value(value: str) -> Optional[str]:
    value = value.strip()
    iso_match = re.search(r"([0-9]{4}-[0-9]{2}-[0-9]{2})", value)
    if iso_match:
        return iso_match.group(1)
    templ_match = re.search(r"\{\{[Ss]tart ?date\|([0-9]{4})\|([0-9]{1,2})\|([0-9]{1,2})", value)
    if not templ_match:
        templ_match = re.search(r"\{\{[Dd]ate\|([0-9]{4})\|([0-9]{1,2})\|([0-9]{1,2})", value)
    if templ_match:
        year, month, day = templ_match.groups()
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    textual = re.search(r"([A-Za-z]+) (\d{1,2}), (\d{4})", value)
    if textual:
        import datetime

        month_name, day, year = textual.groups()
        try:
            dt = datetime.datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def parse_infobox_dates(wikitext: str) -> Tuple[Optional[str], Optional[str]]:
    sdate_match = re.search(r"\|sdate\s*=\s*(.+)", wikitext)
    edate_match = re.search(r"\|edate\s*=\s*(.+)", wikitext)
    sdate = parse_date_value(sdate_match.group(1)) if sdate_match else None
    edate = parse_date_value(edate_match.group(1)) if edate_match else None
    return sdate, edate


def extract_section(wikitext: str, heading: str) -> Optional[str]:
    marker = f"=={heading}=="
    start = wikitext.find(marker)
    if start == -1:
        return None
    remainder = wikitext[start + len(marker):]
    end = remainder.find("\n==")
    if end == -1:
        return remainder
    return remainder[:end]


def extract_templates(text: str, template: str) -> List[str]:
    results = []
    pattern = "{{" + template
    idx = text.find(pattern)
    while idx != -1:
        depth = 0
        i = idx
        while i < len(text):
            if text[i:i + 2] == "{{":
                depth += 1
                i += 2
                continue
            if text[i:i + 2] == "}}":
                depth -= 1
                i += 2
                if depth == 0:
                    results.append(text[idx:i])
                    break
                continue
            i += 1
        idx = text.find(pattern, i)
    return results


def parse_template_params(template: str) -> Dict[str, str]:
    content = template.split("\n", 1)[1] if "\n" in template else ""
    params: Dict[str, str] = {}
    key = None
    buffer = []
    for line in content.splitlines():
        if line.startswith("|"):
            if key is not None:
                params[key] = "".join(buffer).strip()
            if "=" in line:
                key, value = line[1:].split("=", 1)
                key = key.strip()
                buffer = [value]
            else:
                key = line[1:].strip()
                buffer = []
        else:
            buffer.append("\n" + line)
    if key is not None and key not in params:
        params[key] = "".join(buffer).strip()
    return params


def extract_player_from_value(value: str) -> Tuple[Optional[str], Optional[str]]:
    value = value.strip()
    if not value:
        return None, None
    if value.startswith("{{Player"):
        content = value.strip("{}")
        parts = content.split("|")
        if len(parts) >= 2:
            name = parts[1].strip()
            return name, name
    if value.startswith("{{FlagPlayer"):
        content = value.strip("{}")
        parts = content.split("|")
        if len(parts) >= 3:
            name = parts[2].strip()
            link = parts[1].strip()
            return name, link
    if value.startswith("[[") and value.endswith("]]"):
        inner = value[2:-2]
        if "|" in inner:
            link, name = inner.split("|", 1)
            return name.strip(), link.strip()
        return inner.strip(), inner.strip()
    cleaned = value.strip()
    return cleaned, cleaned


def gather_players_from_teamcard(template: str) -> Tuple[str, List[Tuple[str, Optional[str]]], bool]:
    params = parse_template_params(template)
    team = normalize_whitespace(params.get("team", ""))
    qualifier = params.get("qualifier", "")
    qualifier_lower = qualifier.lower()
    is_chinese_team = "china" in qualifier_lower or team in CHINESE_TEAM_NAMES
    players: List[Tuple[str, Optional[str]]] = []
    for key, raw in params.items():
        if re.fullmatch(r"(p|sub|standin)\d+", key):
            name, link = extract_player_from_value(raw)
            if not name:
                continue
            link_key = f"{key}link"
            if link_key in params and params[link_key]:
                link = params[link_key].strip()
            players.append((normalize_whitespace(name), link))
    return team, players, is_chinese_team


def normalize_title(title: str) -> str:
    return title.replace(" ", "_")


def extract_country_from_player_page(wikitext: str) -> Optional[str]:
    match = re.search(r"\|country\s*=\s*(.+)", wikitext)
    if not match:
        match = re.search(r"\|nationality\s*=\s*(.+)", wikitext)
    if not match:
        return None
    value = match.group(1).strip()
    if value.startswith("{{"):
        inner = value.strip("{}")
        parts = inner.split("|")
        parts = [p for p in parts[1:] if p]
        if parts:
            value = parts[0]
        else:
            value = inner.split("|")[0]
    value = re.sub(r"\[\[|\]\]", "", value)
    value = value.replace("flag|", "")
    value = value.strip()
    return value or None


def is_chinese(value: Optional[str]) -> bool:
    if not value:
        return False
    lowered = value.lower()
    return lowered in {
        "china",
        "people's republic of china",
        "pr china",
        "cn",
        "people’s republic of china",
        "prc",
        "mainland china",
    }


def collect_tournaments() -> Dict[str, Dict]:
    tournaments: Dict[str, Dict] = {}
    titles = TARGET_TOURNAMENTS
    for title in titles:
        try:
            raw = fetch_raw_page(title)
        except Exception as exc:  # noqa: BLE001
            print(f"Failed to fetch {title}: {exc}", file=sys.stderr)
            continue
        sdate, edate = parse_infobox_dates(raw)
        if not sdate and not edate:
            continue
        dates = [d for d in (sdate, edate) if d]
        if not any(d.startswith(TARGET_YEAR) for d in dates):
            continue
        participants_section = extract_section(raw, "Participants")
        if not participants_section:
            continue
        tournaments[title] = {
            "sdate": sdate,
            "edate": edate,
            "participants_section": participants_section,
        }
        time.sleep(0.2)
    return tournaments


def collect_players(tournaments: Dict[str, Dict]) -> Dict[str, PlayerEntry]:
    players: Dict[str, PlayerEntry] = {}
    for title, info in tournaments.items():
        section = info["participants_section"]
        templates = extract_templates(section, "TeamCard")
        for tmpl in templates:
            team, team_players, is_chinese = gather_players_from_teamcard(tmpl)
            if not is_chinese:
                continue
            if not team_players:
                continue
            for name, link in team_players:
                identifier = normalize_title(link or name)
                entry = players.setdefault(identifier, PlayerEntry(name=name, link=link))
                entry.teams.add(team)
                entry.tournaments.add(title)
    return players


def annotate_player_countries(players: Dict[str, PlayerEntry]) -> None:
    cache: Dict[str, Optional[str]] = {}
    for identifier, entry in players.items():
        target_title = normalize_title(entry.link or entry.name)
        if target_title in cache:
            entry.country = cache[target_title]
            continue
        attempts = 0
        raw = None
        while attempts < 5:
            attempts += 1
            try:
                raw = fetch_raw_page(target_title)
                break
            except urllib.error.HTTPError as http_err:
                if http_err.code in (429, 503):
                    wait_time = 2.0 * attempts
                    print(
                        f"Rate limited fetching {target_title}, retrying in {wait_time:.1f}s...",
                        file=sys.stderr,
                    )
                    time.sleep(wait_time)
                    continue
                print(f"HTTP error fetching {target_title}: {http_err}", file=sys.stderr)
                break
            except Exception as exc:  # noqa: BLE001
                print(f"Failed to fetch player page {target_title}: {exc}", file=sys.stderr)
                break
        if raw is None:
            cache[target_title] = None
            entry.country = None
            continue
        country = extract_country_from_player_page(raw)
        entry.country = country
        cache[target_title] = country
        time.sleep(0.5)


def build_report(players: Dict[str, PlayerEntry]) -> Dict:
    chinese_players = [
        {
            "name": entry.name,
            "link": entry.link or entry.name,
            "country": entry.country,
            "teams": sorted(entry.teams),
            "tournaments": sorted(entry.tournaments),
        }
        for entry in players.values()
        if is_chinese(entry.country)
    ]
    chinese_players.sort(key=lambda item: (item["name"].lower(), item["tournaments"]))
    return {"year": TARGET_YEAR, "players": chinese_players}


def main(output: str) -> None:
    tournaments = collect_tournaments()
    players = collect_players(tournaments)
    annotate_player_countries(players)
    report = build_report(players)
    Path(output).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"Wrote {len(report['players'])} Chinese players to {output}")


if __name__ == "__main__":
    out_path = sys.argv[1] if len(sys.argv) > 1 else "data/chinese_tier1_players_2025.json"
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    main(out_path)
