"""Досье выбранного продукта в США. Не атрибутирует результаты исследования."""
import calendar
import csv
import io
import json
import re
import time
from datetime import date
from html import escape
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

DRUGS = "https://api.fda.gov/drug/drugsfda.json"
PURPLE = "https://purplebooksearch.fda.gov/downloads"
ACCESS = "https://www.accessdata.fda.gov"
ERRORS = (OSError, HTTPException, ValueError, csv.Error)
MONTHS = "january february march april may june july august september october november december".split()


def read_url(url, timeout):
    request = Request(url, headers={"User-Agent": "IzvarinoRadar/1.0"})
    with urlopen(request, timeout=timeout) as response:
        content = response.read(16_000_001)
    if len(content) > 16_000_000:
        raise ValueError("Слишком большой ответ источника.")
    return content


def normalized(value):
    return " ".join(value.casefold().replace("®", "").replace("™", "").split())


def names_for(name, aliases):
    combination = re.search(r"\+|/|\b(and|plus|with|or)\b", name, re.I)
    values = [name] if combination else [name, *aliases]
    names = []
    for value in values:
        if not isinstance(value, str):
            continue
        term = normalized(value)
        # Strip only a standalone dosing expression, never split a combination.
        if not combination:
            term = re.sub(r"\s+\d+(?:\.\d+)?\s*(?:mg|mcg|g)(?:\s+(?:by mouth|orally|once daily|twice daily))*$", "", term)
            term = re.sub(r"^\d+(?:\.\d+)?\s*(?:mg|mcg|g)\s+", "", term)
        if term and term not in names:
            names.append(term)
    return names


def link(url, label):
    return '<a target="_blank" rel="noopener noreferrer" href="' + escape(url, quote=True) + '">' + escape(label) + '</a>'


def textline(*parts):
    return escape(" · ".join(str(s) for s in parts if s))


def parsed_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}", value):
        return ""
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:])).isoformat()
    except ValueError:
        return ""


def approved_application(record, names, end):
    number = record.get("application_number", "")
    if not re.fullmatch(r"(?:ANDA|NDA|BLA)[0-9]+", number):
        return ""
    products = []
    for product in record.get("products", []):
        brand = product.get("brand_name", "")
        ingredients = [item.get("name", "") for item in product.get("active_ingredients", [])]
        if normalized(brand) in names or (len(ingredients) == 1 and normalized(ingredients[0]) in names):
            products.append(" · ".join(filter(None, [brand, ", ".join(ingredients)])))
    if not products:
        return ""
    actions = [(day, item) for item in record.get("submissions", [])
               for day in [parsed_day(item.get("submission_status_date"))]
               if item.get("submission_status") == "AP" and day and day <= end]
    original = [day for day, item in actions if item.get("submission_type") == "ORIG"]
    if not original:
        return ""
    history = []
    for day, item in sorted(actions, key=lambda a: a[0], reverse=True):
        docs = []
        for doc in item.get("application_docs", []):
            published = parsed_day(doc.get("date"))
            url = urlsplit(doc.get("url") or "")
            if (published and published <= end and url.scheme in {"http", "https"} and
                    url.netloc in {"www.fda.gov", "www.accessdata.fda.gov", "www.accessdata.fda.gov:443"}):
                docs.append(link(url._replace(scheme="https").geturl(), (doc.get("type") or "Документ") + " · " + published))
        event = textline(day, item.get("submission_type"), item.get("submission_number"), item.get("submission_class_code_description"))
        history.append("<li>" + event + (" — " + ", ".join(docs) if docs else "") + "</li>")
    dossier = ACCESS + "/scripts/cder/daf/index.cfm?event=overview.process&ApplNo=" + re.search(r"\d+", number)[0]
    return ('<p><b>' + link(dossier, number) + '</b> · ' + textline(*dict.fromkeys(products)) +
            ' · Первоначальное одобрение заявки: ' + min(original) + '</p><details><summary>Решения и документы до даты среза (' +
            str(len(history)) + ')</summary><ul>' + ''.join(history) + '</ul></details>')


def drugs_content(names, end, read):
    apps = {}
    attempted = [s for s in names if re.fullmatch(r"[\w .,+/()'-]{1,120}", s)]
    incomplete = len(attempted) != len(names)
    requests_left = 20
    try:
        for i in range(0, len(attempted), 5):
            search = " OR ".join(f'{field}:"{term}"' for term in attempted[i:i+5]
                                 for field in ("products.brand_name", "products.active_ingredients.name"))
            skip = 0
            while requests_left:
                requests_left -= 1
                url = DRUGS + "?" + urlencode({"search": search, "limit": 10, "skip": skip})
                try:
                    page = json.loads(read(url))
                except HTTPError as exc:
                    if exc.code == 404 and json.loads(exc.read(4096)).get("error", {}).get("code") == "NOT_FOUND":
                        break
                    raise
                records = page.get("results")
                total = page.get("meta", {}).get("results", {}).get("total")
                if not isinstance(records, list) or not isinstance(total, int) or (not records and skip < total):
                    raise ValueError("Неполная страница Drugs@FDA.")
                for row in records:
                    html = approved_application(row, names, end)
                    if html:
                        apps[row["application_number"]] = html
                skip += len(records)
                if skip >= total:
                    break
            else:
                incomplete = True
                break
    except ERRORS:
        incomplete = True
    content = ('<p>Поиск по названию и синонимам выбранного вмешательства. Названия взяты из текущего справочника. '
               'Решения и документы отфильтрованы по датам FDA до ' + end + ' включительно.</p>')
    if incomplete:
        content += '<p>Проверка неполная. Часть запросов или названий не удалось проверить. Повторите загрузку или проверьте досье вручную.</p>'
    elif not apps:
        content += '<p>По проверенным названиям заявка с датированным первоначальным одобрением к концу среза не найдена.</p>'
    return content + ''.join(apps[k] for k in sorted(apps))


class ArchiveLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.months = {}

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        url = dict(attrs).get("href") or ""
        match = re.fullmatch(re.escape(ACCESS) + r"/drugsatfda_docs/PurpleBook/(\d{4})/purplebook-search-([a-z]+)-data-download\.csv", url, re.I)
        if match and match[2].lower() in MONTHS:
            year, month = int(match[1]), MONTHS.index(match[2].lower()) + 1
            self.months[date(year, month, calendar.monthrange(year, month)[1])] = url


def purple_content(names, end, read):
    index = ArchiveLinks()
    index.feed(read(PURPLE).decode("utf-8-sig"))
    if not index.months:
        raise ValueError("Нет перечня выпусков.")
    available = [day for day in index.months if day.isoformat() <= end]
    if not available:
        return "<p>К концу среза в каталоге нет подходящего завершённого месячного выпуска.</p>"
    month = max(available)
    url = index.months[month]
    raw = read(url)
    try:
        contents = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        contents = raw.decode("cp1252")
    rows = csv.reader(io.StringIO(contents, newline=""))
    needed = {"BLA Number", "Proper Name", "Proprietary Name", "BLA Type"}
    header_count = 0
    headers = None
    data = []
    for row in rows:
        row = [s.strip() for s in row]
        if needed.issubset(row):
            # The changes table precedes the full inventory and repeats its header.
            header_count += 1
            headers = row
            data = []
        elif headers and len(row) == len(headers) and any(row):
            product = dict(zip(headers, row))
            if re.fullmatch(r"\d+", product["BLA Number"]):
                data.append(product)
    if not data or ("changes" in contents.splitlines()[0].lower() and header_count < 2):
        raise ValueError("Не распознан полный перечень продуктов.")
    result = '<p>Последний завершённый выпуск в каталоге к дате среза: ' + link(url, month.strftime("%Y-%m") + " · CSV FDA") + '.</p>'
    matches = [r for r in data if normalized(r["Proper Name"]) in names or normalized(r["Proprietary Name"]) in names]
    if not matches:
        return result + "<p>В этом выпуске запись по проверенным названиям не найдена.</p>"
    for bla in sorted({r["BLA Number"] for r in matches}):
        group = [r for r in matches if r["BLA Number"] == bla]
        fields = [("Тип лицензии", "BLA Type"), ("Держатель", "Applicant"), ("Форма", "Dosage Form"),
                  ("Дозировка", "Strength"), ("Путь введения", "Route of Administration"),
                  ("Одобрение этой формы / записи", "Approval Date"), ("Статус лицензии", "Licensure"),
                  ("Маркетинговый статус", "Marketing Status"), ("Референтный препарат", "Ref. Product Proprietary Name"),
                  ("Референтное вещество", "Ref. Product Proper Name")]
        result += '<p><b>' + textline("BLA " + bla, group[0]["Proprietary Name"], group[0]["Proper Name"], group[0]["BLA Type"]) + '</b></p>'
        for r in group:
            title = textline(r.get("Strength"), r.get("Dosage Form"), r.get("Product Presentation")) or "Запись продукта"
            result += '<details><summary>' + title + '</summary><dl>' + ''.join(
                '<dt>' + label + '</dt><dd>' + escape(r[key]) + '</dd>' for label, key in fields if r.get(key)) + '</dl></details>'
    # Reference fields are an explicit FDA relationship, distinct from an identity match.
    brands = {normalized(r["Proprietary Name"]) for r in matches} - {""}
    related = sorted({textline(r["Proprietary Name"], r["Proper Name"], "BLA " + r["BLA Number"], r["BLA Type"])
                      for r in data if normalized(r.get("Ref. Product Proprietary Name", "")) in brands
                      and r["BLA Number"] not in {m["BLA Number"] for m in matches}})
    if related:
        result += '<details><summary>Продукты, для которых FDA указывает этот референтный препарат (' + str(len(related)) + ')</summary><ul>'
        result += ''.join('<li>' + item + '</li>' for item in related) + '</ul></details>'
    return result


SOURCES = {"includeDrugsFDA": ("drugs-fda", "Drugs@FDA", drugs_content, "https://www.accessdata.fda.gov/scripts/cder/daf/"),
           "includePurpleBook": ("purple-book", "Purple Book", purple_content, PURPLE)}


def sections(args, name, aliases, end, fetch=read_url):
    names = names_for(name, aliases)
    nav, bodies = [], []
    for flag, (anchor, title, lookup, source_url) in SOURCES.items():
        enabled = args.get(flag, False)
        if not isinstance(enabled, bool):
            raise ValueError("Некорректный режим загрузки " + title + ".")
        if not enabled:
            continue
        deadline = time.monotonic() + 35

        def read(url):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            return fetch(url, min(12, remaining))

        try:
            content = lookup(names, end, read)
        except ERRORS:
            content = "<p>Не удалось проверить источник. Повторите загрузку или откройте реестр вручную.</p>"
        nav.append('<a href="#' + anchor + '">' + title + '</a>')
        bodies.append('<section id="' + anchor + '"><h2>' + title + ' · ' + escape(name) + '</h2>'
                      '<p>Регуляторные сведения США о продукте. Применимость к показанию и группе этого исследования требует отдельной проверки.</p>' +
                      content + '<p>' + link(source_url, "Открыть " + title) + '</p></section>')
    return "".join(nav), "".join(bodies)
