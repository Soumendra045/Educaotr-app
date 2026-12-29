"""
Domain-specific certificate verification helpers ported from allinone-python-backend.
Only includes the active verifiers referenced by FDP Learning (no Selenium/browser deps,
no hardcoded cloud credentials).
"""

import asyncio
import base64
import io
import logging
import re
import unicodedata
from urllib.parse import urlparse

import httpx
import requests
from bs4 import BeautifulSoup
from cachetools import TTLCache
from fastapi import HTTPException
from fuzzywuzzy import fuzz
from PyPDF2 import PdfReader

logger = logging.getLogger(__name__)


def clean_text(input_text: str) -> str:
    return " ".join((input_text or "").split())


def clean_sentence(sentence: str) -> str:
    sentence = re.sub(r"[\n.&*$)9速(]", "", sentence or "")
    sentence = sentence.lower()
    return sentence.replace(" ", "")


def match_percent(name: str, verify_name: str) -> int:
    name_clean = re.findall(r"\b[a-zA-Z]+\b", name or "")
    verify_name_clean = re.findall(r"\b[a-zA-Z]+\b", verify_name or "")
    name_sorted = sorted(name_clean)
    verify_name_sorted = sorted(verify_name_clean)
    return fuzz.token_set_ratio(" ".join(verify_name_sorted), " ".join(name_sorted))


def clean_value(value: str) -> str:
    if not value:
        return ""
    return re.sub(r"[^a-z0-9]", "", value.lower())


def remove_bracket_if_present(value: str) -> str:
    if "[" in value and "]" in value:
        return re.sub(r"\[.*?\]", "", value).strip()
    return value.strip()


def normalize_pdf_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\x00", "fi")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def normalize_text_for_match(sentence: str) -> str:
    sentence = (sentence or "").lower()
    sentence = re.sub(r"[^a-zA-Z0-9\s]", "", sentence)
    return re.sub(r"\s+", " ", sentence).strip()


def calculate_fuzzy_match_score(a: str, b: str) -> int:
    return fuzz.token_set_ratio(a, b)


async def paloalto_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(paloalto_verify2, multipartFile, url_link, name, cname)


def paloalto_verify2(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if reader.pages:
            text = reader.pages[0].extract_text() or ""
            for link in text.split("\n"):
                if match_percent(name, clean_sentence(link)) > 30:
                    data["name"] = clean_sentence(link)
                    data["nstatus"] = True
                    break
            for link in text.split("\n"):
                if match_percent(cname, clean_sentence(link)) > 20:
                    data["course"] = clean_sentence(link)
                    data["cstatus"] = True
                    break
        return data
    except Exception:
        return data


async def juniper_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(juniper_verify2, multipartFile, url_link, name, cname)


def juniper_verify2(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if reader.pages:
            text = reader.pages[0].extract_text() or ""
            for link in text.split("\n"):
                if match_percent(name, clean_sentence(link)) > 30:
                    data["name"] = clean_sentence(link)
                    data["nstatus"] = True
                    break
            for link in text.split("\n"):
                if match_percent(cname, clean_sentence(link)) > 30:
                    data["course"] = clean_sentence(link)
                    data["cstatus"] = True
                    break
        return data
    except Exception:
        return data


async def alteryx_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(alteryx_verify2, multipartFile, url_link, name, cname)


def alteryx_verify2(multipartFile, url_link, name, cernm):
    data = {"nstatus": False, "cstatus": False}
    if url_link and url_link.endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(multipartFile))
            if reader.pages:
                text = reader.pages[0].extract_text() or ""
                for line in text.split("\n"):
                    if match_percent(name, clean_sentence(line)) > 65:
                        data["name"] = clean_sentence(line)
                        data["nstatus"] = True
                        break
                for line in text.split("\n"):
                    if match_percent(cernm, clean_sentence(line)) > 25:
                        data["course"] = clean_sentence(line)
                        data["cstatus"] = True
                        break
                for line in text.split("\n"):
                    match = re.search(r"\b(\d+)%$", line.strip())
                    if match:
                        data["mark"] = match.group(1)
                        break
            return data
        except Exception:
            return data
    else:
        try:
            response = requests.get(url_link, timeout=20)
            response.raise_for_status()
        except requests.RequestException as e:
            raise HTTPException(status_code=500, detail=f"Failed to fetch URL: {e}")
        soup = BeautifulSoup(response.text, "html.parser")
        links2 = soup.find_all("meta", {"property": "og:title"})
        for link in links2:
            if match_percent(name, clean_sentence(str(link))) > 25:
                data["name"] = clean_sentence(str(link))
                data["nstatus"] = True
                break
        for link in links2:
            if match_percent(cernm, clean_sentence(str(link))) > 25:
                data["course"] = clean_sentence(str(link))
                data["cstatus"] = True
                break
        for link in links2:
            credly_content = clean_sentence(f"{cernm}wasissuedbyalteryxto{name}")
            if match_percent(credly_content, clean_sentence(str(link.get("content", "")))) > 50:
                data["name"] = name
                data["nstatus"] = True
                data["course"] = cernm
                data["cstatus"] = True
                break
    return data


async def uipath_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(uipath_verify2, multipartFile, url_link, name, cname)


def uipath_verify2(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if reader.pages:
            text = reader.pages[0].extract_text() or ""
            for line in text.split("\n"):
                cleaned = clean_sentence(line.strip())
                if match_percent(name, cleaned) > 70:
                    data["name"] = cleaned
                    data["nstatus"] = True
                    break
            for line in text.split("\n"):
                cleaned = clean_sentence(line.strip())
                if match_percent(cname, cleaned) > 50:
                    data["course"] = cleaned
                    data["cstatus"] = True
                    break
        return data
    except Exception:
        return data


# Fortinet portal verification
RE_FORTINET_URL_CODE = re.compile(r"[?&]code=([A-Za-z0-9]+)")
RE_FORTINET_SESSKEY = re.compile(
    r'name=["\']sesskey["\'][^>]*?value=["\']([^"\']+)["\']|"sesskey":\s*"([^"]+)"'
)
RE_FORTINET_PDF_CODE = re.compile(
    r"Certification\s+validation\s+number:\s*([A-Za-z0-9]+)", re.IGNORECASE
)
RE_FORTINET_OFFLINE_NAME = re.compile(
    r"This certifies that\s*\n\s*(.*?)\s*\n\s*has achieved", re.DOTALL | re.IGNORECASE
)
RE_FORTINET_OFFLINE_COURSE = re.compile(
    r"has achieved\s*\n\s*(.*?)\s*\n\s*Date of achievement", re.DOTALL | re.IGNORECASE
)

FORTINET_CACHE = TTLCache(maxsize=10000, ttl=86400)
FORTINET_PORTAL_URL = "https://training.fortinet.com/admin/tool/certificate/index.php"
FORTINET_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_fortinet_http_client: httpx.AsyncClient | None = None


def get_fortinet_http_client() -> httpx.AsyncClient:
    global _fortinet_http_client
    if _fortinet_http_client is None or _fortinet_http_client.is_closed:
        _fortinet_http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=3.0, read=7.0, write=5.0, pool=5.0),
            follow_redirects=True,
            headers=FORTINET_HEADERS,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
        )
    return _fortinet_http_client


def _extract_pdf_data_sync(multipartFile) -> tuple[str, str | None]:
    try:
        raw_bytes = multipartFile
        if isinstance(raw_bytes, str):
            if "," in raw_bytes:
                raw_bytes = raw_bytes.split(",", 1)[1]
            try:
                raw_bytes = base64.b64decode(raw_bytes)
            except Exception:
                pass
        if not raw_bytes:
            return "", None

        reader = PdfReader(io.BytesIO(raw_bytes))
        if not reader.pages:
            return "", None

        raw_text = reader.pages[0].extract_text() or ""
        has_fortinet = "training.fortinet.com" in raw_text or "fortinet" in raw_text.lower()
        has_cert_marker = (
            "certification validation number" in raw_text.lower()
            or "this certifies that" in raw_text.lower()
        )
        if not (has_fortinet and has_cert_marker):
            return "", None

        code_match = RE_FORTINET_PDF_CODE.search(raw_text)
        cert_code = code_match.group(1).strip() if code_match else None
        return raw_text, cert_code
    except Exception as e:
        logger.debug("Fortinet PDF extraction error: %s", e)
        return "", None


async def query_fortinet_portal(code: str) -> dict:
    res = {"valid": False, "name": "", "course": "", "status": ""}
    if not code:
        return res

    clean_code = code.strip()
    if clean_code in FORTINET_CACHE:
        return FORTINET_CACHE[clean_code]

    client = get_fortinet_http_client()
    try:
        r1 = await client.get(FORTINET_PORTAL_URL)
        if r1.status_code != 200:
            return res

        sesskey_match = RE_FORTINET_SESSKEY.search(r1.text)
        if sesskey_match:
            sesskey = sesskey_match.group(1) or sesskey_match.group(2)
        else:
            soup1 = BeautifulSoup(r1.text, "html.parser")
            tag = soup1.find("input", {"name": "sesskey"})
            if not tag:
                return res
            sesskey = tag["value"]

        payload = {
            "sesskey": sesskey,
            "_qf__tool_certificate_verify_certificate_form": "1",
            "code": clean_code,
            "verify": "Verify",
        }
        r2 = await client.post(FORTINET_PORTAL_URL, data=payload)
        if r2.status_code != 200 or "This certificate is valid" not in r2.text:
            return res

        soup2 = BeautifulSoup(r2.text, "html.parser")
        table = soup2.find("table")
        if table:
            details = {}
            for row in table.find_all("tr"):
                cells = [c.get_text(strip=True) for c in row.find_all(["th", "td"])]
                if len(cells) == 2:
                    details[cells[0].lower()] = cells[1]

            res["valid"] = True
            res["name"] = details.get("full name", "")
            res["course"] = details.get("certificate", "")
            res["status"] = details.get("status", "")
            FORTINET_CACHE[clean_code] = res
    except httpx.TimeoutException:
        logger.warning("Timeout querying Fortinet portal for code: %s", clean_code)
    except Exception as e:
        logger.error("Error querying Fortinet portal: %s", e)

    return res


def is_fortinet_course_match(expected_course: str, actual_course: str, raw_expected: str | None = None) -> bool:
    if not actual_course:
        return False

    exp_str = (raw_expected or expected_course or "").strip()
    act_str = actual_course.strip()

    if clean_sentence(exp_str) == clean_sentence(act_str):
        return True

    def normalize_roman(text: str) -> str:
        text = re.sub(r"\bVIII\b", "8", text, flags=re.IGNORECASE)
        text = re.sub(r"\bVII\b", "7", text, flags=re.IGNORECASE)
        text = re.sub(r"\bVI\b", "6", text, flags=re.IGNORECASE)
        text = re.sub(r"\bIV\b", "4", text, flags=re.IGNORECASE)
        text = re.sub(r"\bV\b", "5", text, flags=re.IGNORECASE)
        text = re.sub(r"\bIII\b", "3", text, flags=re.IGNORECASE)
        text = re.sub(r"\bII\b", "2", text, flags=re.IGNORECASE)
        text = re.sub(r"\bI\b", "1", text, flags=re.IGNORECASE)
        return text

    norm_exp = normalize_roman(exp_str)
    norm_act = normalize_roman(act_str)

    exp_nums = set(re.findall(r"\d+", norm_exp))
    act_nums = set(re.findall(r"\d+", norm_act))
    if (exp_nums or act_nums) and exp_nums != act_nums:
        return False

    toks_exp = sorted(re.findall(r"[a-zA-Z0-9]+", norm_exp.lower()))
    toks_act = sorted(re.findall(r"[a-zA-Z0-9]+", norm_act.lower()))
    if toks_exp == toks_act:
        return True

    return fuzz.token_set_ratio(" ".join(toks_exp), " ".join(toks_act)) >= 70


async def fortinet_verification2(multipartFile, url_link, name, cernm):
    c_name = clean_sentence(name)
    c_cname = clean_sentence(cernm)
    return await fortinet_verify2(multipartFile, url_link, c_name, c_cname, raw_name=name, raw_cname=cernm)


async def fortinet_verify2(multipartFile, url_link, name, cernm, raw_name=None, raw_cname=None):
    data = {"nstatus": False, "cstatus": False}
    cert_code = None

    if url_link and isinstance(url_link, str) and url_link.strip():
        u = url_link.strip()
        code_match = RE_FORTINET_URL_CODE.search(u)
        if code_match:
            cert_code = code_match.group(1).strip()
        elif len(u) >= 8 and u.isalnum():
            cert_code = u

    pdf_text = ""
    if multipartFile:
        pdf_text, pdf_cert_code = await asyncio.to_thread(_extract_pdf_data_sync, multipartFile)
        if not pdf_text:
            return data
        if not cert_code and pdf_cert_code:
            cert_code = pdf_cert_code

    if cert_code:
        portal_result = await query_fortinet_portal(cert_code)
        if portal_result.get("valid"):
            official_name = portal_result.get("name", "")
            official_course = portal_result.get("course", "")

            cleaned_official_name = clean_sentence(official_name)
            if match_percent(name, cleaned_official_name) > 60 or match_percent(raw_name or name, official_name) > 60:
                data["name"] = cleaned_official_name
                data["nstatus"] = True

            cleaned_official_course = clean_sentence(official_course)
            if is_fortinet_course_match(cernm, official_course, raw_expected=raw_cname):
                data["course"] = cleaned_official_course
                data["cstatus"] = True

            data["cert_code"] = cert_code
            return data

    if pdf_text and not data["nstatus"] and not data["cstatus"]:
        if "training.fortinet.com" in pdf_text and "certification validation number" in pdf_text.lower():
            name_m = RE_FORTINET_OFFLINE_NAME.search(pdf_text)
            extracted_name = name_m.group(1).strip() if name_m else ""
            course_m = RE_FORTINET_OFFLINE_COURSE.search(pdf_text)
            extracted_course = course_m.group(1).strip() if course_m else ""

            if extracted_name:
                c_extracted_name = clean_sentence(extracted_name)
                if match_percent(name, c_extracted_name) > 60 or match_percent(raw_name or name, extracted_name) > 60:
                    data["name"] = c_extracted_name
                    data["nstatus"] = True

            if extracted_course:
                c_extracted_course = clean_sentence(extracted_course)
                if is_fortinet_course_match(cernm, extracted_course, raw_expected=raw_cname):
                    data["course"] = c_extracted_course
                    data["cstatus"] = True

            if cert_code:
                data["cert_code"] = cert_code

    return data


async def zscaler_verification2(multipartFile, url_link, name, cernm):
    raw_name = name
    raw_cname = cernm
    return await asyncio.to_thread(
        zscaler_verify2,
        multipartFile,
        url_link,
        clean_sentence(name),
        clean_sentence(cernm),
        raw_name,
        raw_cname,
    )


def zscaler_verify2(multipartFile, url_link, name, cernm, raw_name=None, raw_cname=None):
    data = {"nstatus": False, "cstatus": False}
    if multipartFile:
        try:
            if isinstance(multipartFile, str):
                try:
                    multipartFile = base64.b64decode(multipartFile)
                except Exception:
                    pass
            reader = PdfReader(io.BytesIO(multipartFile))
            if reader.pages:
                text = reader.pages[0].extract_text() or ""
                lines = [clean_sentence(i.strip()) for i in text.split("\n") if i.strip()]
                name_candidates = []
                course_candidates = []

                for index, line in enumerate(lines):
                    if "certificateofcompletion" in line.lower() and index + 1 < len(lines):
                        name_candidates.append(lines[index + 1])
                    if "hasearned" in line.lower():
                        if index - 1 >= 0:
                            name_candidates.append(lines[index - 1])
                        if index - 2 >= 0:
                            name_candidates.append(lines[index - 2] + lines[index - 1])
                        if index + 1 < len(lines):
                            course_candidates.append(lines[index + 1])
                            if index + 2 < len(lines):
                                course_candidates.append(lines[index + 1] + lines[index + 2])

                for cand in name_candidates:
                    if not cand:
                        continue
                    score_raw = match_percent(raw_name, cand) if raw_name else 0
                    if match_percent(name, cand) > 45 or score_raw > 45 or name in cand.lower() or cand.lower() in name:
                        data["name"] = cand
                        data["nstatus"] = True
                        break

                for cand_c in course_candidates:
                    if not cand_c:
                        continue
                    score_c_raw = match_percent(raw_cname, cand_c) if raw_cname else 0
                    if match_percent(cernm, cand_c) > 45 or score_c_raw > 45 or cernm in cand_c.lower() or cand_c.lower() in cernm:
                        data["course"] = cand_c
                        data["cstatus"] = True
                        break

                if not data["cstatus"]:
                    for line in lines:
                        score_c_raw = match_percent(raw_cname, line) if raw_cname else 0
                        if match_percent(cernm, line) > 45 or score_c_raw > 45 or cernm in line.lower() or line.lower() in cernm:
                            data["course"] = line
                            data["cstatus"] = True
                            break
            return data
        except Exception:
            return data
    elif url_link and str(url_link).strip():
        url_link = str(url_link).strip()
        try:
            parsed = urlparse(url_link)
            hostname = (parsed.hostname or "").lower()
            if parsed.scheme not in ("http", "https"):
                return data
            allowed_suffixes = ("zscaler.com", "skilljar.com")
            if not any(hostname == d or hostname.endswith("." + d) for d in allowed_suffixes):
                return data

            headers = {
                "Content-Type": "application/json",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
                ),
            }
            response = requests.get(url_link, headers=headers, timeout=15)
            response.raise_for_status()
            html_content = response.text
            if "skilljar.com" in hostname and "zscaler" not in html_content.lower():
                return data

            soup = BeautifulSoup(html_content, "html.parser")
            best_name_match, best_name_score = None, 0
            for el in soup.find_all(["td", "h1", "h2", "h3", "span", "p", "div"]):
                txt = el.get_text(strip=True)
                c_txt = clean_sentence(txt)
                if not c_txt or len(c_txt) > 60:
                    continue
                eff = max(match_percent(name, c_txt), match_percent(raw_name, txt) if raw_name else 0)
                if name in c_txt or c_txt in name:
                    eff = max(eff, 90)
                if eff > best_name_score:
                    best_name_score, best_name_match = eff, c_txt
            if best_name_score > 50:
                data["name"] = best_name_match
                data["nstatus"] = True

            best_course_match, best_course_score = None, 0
            ignored_ui_texts = {
                "copyverifyurl",
                "downloadaspdf",
                "poweredbyopensinnewtab",
                "copy",
                "verify",
                "copyverify",
                "verifyurl",
            }
            for el in soup.find_all(["td", "a", "h1", "h2", "h3", "span", "p"]):
                txt = el.get_text(strip=True)
                c_txt = clean_sentence(txt)
                if not c_txt or c_txt in ignored_ui_texts or len(c_txt) > 120:
                    continue
                eff = max(match_percent(cernm, c_txt), match_percent(raw_cname, txt) if raw_cname else 0)
                if cernm in c_txt or c_txt in cernm:
                    eff = max(eff, 90)
                if eff > best_course_score:
                    best_course_score, best_course_match = eff, c_txt
            if best_course_score > 50:
                data["course"] = best_course_match
                data["cstatus"] = True
            return data
        except Exception:
            return data
    return data


async def bently_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(bently_verify2, multipartFile, url_link, name, cname)


def bently_verify2(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    if url_link is not None:
        if url_link.endswith(".pdf"):
            try:
                reader = PdfReader(io.BytesIO(multipartFile))
                text = reader.pages[0].extract_text() or ""
                for line in text.split("\n"):
                    if match_percent(name, clean_sentence(line)) > 65:
                        data["name"] = clean_sentence(line)
                        data["nstatus"] = True
                        break
                for line in text.split("\n"):
                    if clean_sentence(line) == cname:
                        data["course"] = clean_sentence(line)
                        data["cstatus"] = True
                        break
                return data
            except Exception:
                return data
        else:
            try:
                response = requests.get(url_link, timeout=20)
                response.raise_for_status()
            except requests.RequestException as e:
                raise HTTPException(status_code=500, detail=f"Failed to fetch URL: {e}")
            soup = BeautifulSoup(response.text, "html.parser")
            links2 = soup.find_all("meta", {"property": "og:title"})
            for link in links2:
                if match_percent(name, clean_sentence(str(link))) > 25:
                    data["name"] = clean_sentence(str(link))
                    data["nstatus"] = True
                    break
            for link in links2:
                if match_percent(cname, clean_sentence(str(link))) > 25:
                    data["course"] = clean_sentence(str(link))
                    data["cstatus"] = True
                    break
            for link in links2:
                credly_content = clean_sentence(f"{cname}wasissuedbybentleysystemsto{name}")
                if match_percent(credly_content, clean_sentence(str(link.get("content", "")))) > 50:
                    data["name"] = name
                    data["nstatus"] = True
                    data["course"] = cname
                    data["cstatus"] = True
                    break
    return data


async def employability_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(employability_verify2, multipartFile, url_link, name, cname)


def employability_verify2(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if reader.pages:
            text = reader.pages[0].extract_text() or ""
            for link in text.split("\n"):
                if match_percent(name, clean_sentence(link)) > 30:
                    data["name"] = clean_sentence(link)
                    data["nstatus"] = True
                    break
            for link in text.split("\n"):
                if match_percent(cname, clean_sentence(link)) > 30:
                    data["course"] = clean_sentence(link)
                    data["cstatus"] = True
                    break
            for line in text.split("\n"):
                match = re.search(r"(?<=Score: )(.*)(?= %)", line.strip())
                if match:
                    data["mark"] = match.group(1)
                    break
        return data
    except Exception:
        return data


async def midas_verification2(multipartFile, url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(midas_verify2, multipartFile, url_link, name, cname)


def midas_verify2(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if reader.pages:
            text = reader.pages[0].extract_text() or ""
            for link in text.split("\n"):
                if match_percent(name, clean_sentence(link)) > 35:
                    data["name"] = clean_sentence(link)
                    data["nstatus"] = True
                    break
            for link in text.split("\n"):
                if match_percent(cname, clean_sentence(link)) > 30:
                    data["course"] = clean_sentence(link)
                    data["cstatus"] = True
                    break
        return data
    except Exception:
        return data


async def aws_verification2(url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(aws_verify2, url_link, name, cname)


def aws_verify2(url_link, name, cernm):
    data = {"cstatus": False, "nstatus": False}
    try:
        response = requests.get(url_link, timeout=20)
        response.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch URL: {e}")
    soup = BeautifulSoup(response.text, "html.parser")
    links2 = soup.find_all("meta", {"property": "og:title"})
    for link in links2:
        if match_percent(name, clean_sentence(str(link))) > 25:
            data["name"] = clean_sentence(str(link))
            data["nstatus"] = True
            break
    for link in links2:
        if match_percent(cernm, clean_sentence(str(link))) > 25:
            data["course"] = clean_sentence(str(link))
            data["cstatus"] = True
            break
    for link in links2:
        credly_content = clean_sentence(
            f"{cernm}wasissuedbyamazonwebservicestrainingandcertificationto{name}"
        )
        if match_percent(credly_content, clean_sentence(str(link.get("content", "")))) > 50:
            data["name"] = name
            data["nstatus"] = True
            data["course"] = cernm
            data["cstatus"] = True
            break
    return data


async def celonis_verification2(url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(celonis_verify2, url_link, name, cname)


def celonis_verify2(url_link, name, cernm):
    data = {"cstatus": False, "nstatus": False}
    try:
        response = requests.get(url_link, timeout=20)
        response.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch URL: {e}")
    soup = BeautifulSoup(response.text, "html.parser")
    links2 = soup.find_all("meta", {"property": "og:title"})
    for link in links2:
        if match_percent(name, clean_sentence(str(link))) > 25:
            data["name"] = clean_sentence(str(link))
            data["nstatus"] = True
            break
    for link in links2:
        if match_percent(cernm, clean_sentence(str(link))) > 25:
            data["course"] = clean_sentence(str(link))
            data["cstatus"] = True
            break
    for link in links2:
        credly_content = clean_sentence(f"{cernm}wasissuedbycelonisto{name}")
        if match_percent(credly_content, clean_sentence(str(link.get("content", "")))) > 50:
            data["name"] = name
            data["nstatus"] = True
            data["course"] = cernm
            data["cstatus"] = True
            break
    return data


async def microchip_verification2(url_link, name, cernm):
    name = clean_sentence(name)
    cname = clean_sentence(cernm)
    return await asyncio.to_thread(microchip_verify2, url_link, name, cname)


def microchip_verify2(url_link, name, cernm):
    data = {"cstatus": False, "nstatus": False}
    try:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
            ),
        }
        response = requests.get(url_link, headers=headers, timeout=20)
        if response.status_code == 404:
            return {
                "cstatus": False,
                "nstatus": False,
                "reason": "The certificate URL is invalid or does not exist (404)",
            }
        response.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch URL: {e}")
    soup = BeautifulSoup(response.text, "html.parser")
    for link in soup.find_all("td"):
        if match_percent(name, clean_sentence(link.text)) >= 80:
            data["name"] = clean_sentence(link.text)
            data["nstatus"] = True
            break
    for link in soup.find_all("a"):
        if match_percent(cernm, clean_sentence(link.text)) >= 16:
            data["course"] = clean_sentence(link.text)
            data["cstatus"] = True
            break
    return data


async def aws_new_verifications(multipartFile, url_link, name, cernm):
    return await asyncio.to_thread(aws_new_verify, multipartFile, url_link, name, cernm)


def aws_new_verify(multipartFile, url_link, name, cname):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if not reader.pages:
            return data
        text = reader.pages[0].extract_text() or ""
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        profile_name = clean_value(name)
        profile_cname = clean_value(cname)

        for link in lines:
            link_name = clean_value(link)
            if link_name and link_name in profile_name:
                data["name"] = link
                data["nstatus"] = True
                break

        matched_courses = []
        for i in range(len(lines)):
            for window in (1, 2, 3):
                combined = " ".join(lines[i : i + window])
                cleaned_course = remove_bracket_if_present(combined)
                link_cname = clean_value(cleaned_course)
                if profile_cname in link_cname:
                    matched_courses.append(
                        {"course": cleaned_course, "normalized": link_cname, "score": len(link_cname)}
                    )

        if matched_courses:
            exact_matches = [item for item in matched_courses if item["normalized"] == profile_cname]
            best_match = min(exact_matches or matched_courses, key=lambda x: x["score"])
            data["course"] = best_match["course"]
            data["cstatus"] = True
        return data
    except Exception:
        return data


async def altair_verification2(multipartFile, url_link, name, cernm):
    c_name = clean_sentence(name)
    c_cname = clean_sentence(cernm)
    return await asyncio.to_thread(
        altair_verify2, multipartFile, url_link, c_name, c_cname, name, cernm
    )


def altair_verify2(multipartFile, url_link, name, cname, raw_name=None, raw_cname=None):
    data = {"nstatus": False, "cstatus": False}
    if not multipartFile:
        return data
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if reader.pages:
            text = normalize_pdf_text(reader.pages[0].extract_text() or "")
            lines = [line.strip() for line in text.split("\n") if line.strip()]

            for link in lines:
                c_link = clean_sentence(link)
                if match_percent(name, c_link) > 25 or match_percent(raw_name or name, link) > 25:
                    data["name"] = c_link
                    data["nstatus"] = True
                    break

            if not data["nstatus"] and raw_name and name in clean_sentence(text):
                data["name"] = name
                data["nstatus"] = True

            for link in lines:
                c_link = clean_sentence(link)
                if match_percent(cname, c_link) > 30 or match_percent(raw_cname or cname, link) > 30:
                    data["course"] = c_link
                    data["cstatus"] = True
                    break

            if not data["cstatus"]:
                for link in lines:
                    c_link = clean_sentence(link)
                    if cname == c_link:
                        data["course"] = c_link
                        data["cstatus"] = True
                        break

            if not data["cstatus"] and cname and cname in clean_sentence(text):
                data["course"] = cname
                data["cstatus"] = True
        return data
    except Exception:
        return data


async def mendix_verification2(multipartFile, name, cernm):
    return await asyncio.to_thread(_mendix_verify2_sync, multipartFile, name, cernm)


def _mendix_verify2_sync(multipartFile, name, cernm):
    data = {"nstatus": False, "cstatus": False}
    try:
        reader = PdfReader(io.BytesIO(multipartFile))
        if not reader.pages:
            return data
        text = reader.pages[0].extract_text() or ""
        lines = text.split("\n")

        for link in lines:
            cleaned = normalize_text_for_match(link)
            if calculate_fuzzy_match_score(name, cleaned) > 85:
                data["name"] = cleaned
                data["nstatus"] = True
                break

        keywords = ("certification", "developer", "course", "program")
        for link in lines:
            cleaned = normalize_text_for_match(link)
            if any(k in cleaned for k in keywords) and calculate_fuzzy_match_score(cernm, cleaned) > 40:
                data["course"] = cleaned
                data["cstatus"] = True
                break

        if not data["cstatus"]:
            for link in lines:
                cleaned = normalize_text_for_match(link)
                if cernm == cleaned:
                    data["course"] = cleaned
                    data["cstatus"] = True
                    break
        return data
    except Exception:
        return data
