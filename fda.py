"""Dated FDA notices and Drug Trials Snapshots. No third-party dependencies."""
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timezone
from html import escape
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://www.fda.gov"
NOTICES = BASE + "/drugs/cancer-approvals/oncology-cancerhematologic-malignancies-approval-notifications"
SNAPSHOTS = BASE + "/drugs/drug-approvals-and-databases/drug-trials-snapshots"
CATALOGS = ((NOTICES, "Онкологические одобрения FDA"), (SNAPSHOTS, "Drug Trials Snapshots"))
NCT = re.compile(r"\bNCT[0-9]{8}\b", re.I)
MAX_PAGE = 3_000_000


def fda_url(url):
    address = urlsplit(url)
    return address.scheme == "https" and address.netloc == "www.fda.gov" and address.path.startswith("/drugs/")


class FDARedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not fda_url(newurl):
            raise ValueError("Перенаправление за пределы раздела FDA.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, timeout):
    if not fda_url(url):
        raise ValueError("Неизвестный адрес FDA.")
    req = Request(url, headers={"User-Agent": "Izvarino-Radar/1.0", "Accept": "text/html"})
    with build_opener(FDARedirect()).open(req, timeout=timeout) as response:
        raw = response.read(MAX_PAGE + 1)
        if len(raw) > MAX_PAGE or response.headers.get_content_type() != "text/html":
            raise ValueError("Неожиданный формат или размер страницы FDA.")
        return raw.decode(response.headers.get_content_charset() or "utf-8")


class Node:
    def __init__(self, tag, attrs=()):
        self.tag, self.attrs, self.parts = tag, dict(attrs), []

    def nodes(self, tag):
        for child in self.parts:
            if isinstance(child, Node):
                if child.tag == tag:
                    yield child
                yield from child.nodes(tag)

    def text(self):
        return "".join(p if isinstance(p, str) else p.text() for p in self.parts)


class Page(HTMLParser):
    void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]
        self.feed(raw)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].parts.append(node)
        if tag not in self.void:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].parts.append(data)


def words(s):
    return " ".join(re.findall(r"[^\W_]+", s.casefold()))


def index_rows(raw):
    rows = []
    for tr in Page(raw).root.nodes("tr"):
        cells = list(tr.nodes("td"))
        if len(cells) < 3:
            continue
        anchor = next(cells[0].nodes("a"), None)
        if anchor is None:
            continue
        href = urljoin(BASE, anchor.attrs.get("href") or "")
        if not fda_url(href):
            continue
        try:
            day = datetime.strptime(cells[2].text().strip(), "%m/%d/%Y").date().isoformat()
        except ValueError:
            continue
        title = " ".join(anchor.text().split())
        rows.append((day, href, title, words(cells[0].text()+" "+cells[1].text())))
    if not rows:
        raise ValueError("Таблица каталога FDA недоступна.")
    return rows


# Preserve table headers, spans, units, footnotes and neighboring paragraphs as
# document-level evidence. Never import scripts, attributes or interactive links.
SAFE = set("p h2 h3 h4 h5 h6 table caption thead tbody tfoot tr td th ol ul li dl dt dd sup sub strong em b i blockquote".split())
OMIT = {"script", "style", "noscript", "aside", "nav", "footer", "form", "button", "svg", "iframe"}


def original(node):
    if node.tag in OMIT:
        return ""
    if node.tag == "br":
        return "<br>"
    content = "".join(escape(part) if isinstance(part, str) else original(part) for part in node.parts)
    if node.tag not in SAFE:
        return content
    span = ""
    if node.tag in {"th", "td"}:
        for key in ("colspan", "rowspan"):
            value = node.attrs.get(key) or ""
            if re.fullmatch(r"[1-9][0-9]?", value):
                span += f' {key}="{value}"'
    return f"<{node.tag}{span}>{content}</{node.tag}>"


def material(raw, nct, cutoff):
    article = next(Page(raw).root.nodes("article"), None)
    if article is None:
        raise ValueError("Статья FDA недоступна.")
    body = next((d for d in article.nodes("div") if d.attrs.get("role") == "main"), None)
    if body is None:
        raise ValueError("Не распознан основной текст FDA.")
    fragment = original(body)
    # Match visible text, including identifiers separated by inline markup.
    visible = " ".join(Page(fragment).root.text().split())
    ids = {i.upper() for i in NCT.findall(visible)}
    for anchor in body.nodes("a"):
        url = urlsplit(urljoin(BASE, anchor.attrs.get("href") or ""))
        if url.hostname in ("clinicaltrials.gov", "www.clinicaltrials.gov"):
            ids.update(i.upper() for i in NCT.findall(url.path))
    if nct not in ids:
        return None, False
    dates = []
    for stamp in article.nodes("time"):
        try:
            dates.append(date.fromisoformat((stamp.attrs.get("datetime") or "")[:10]).isoformat())
        except ValueError:
            pass
    if not dates or max(dates) > cutoff:
        return None, True
    excerpts = []
    if len(ids) == 1:
        for paragraph in body.nodes("p"):
            text = " ".join(paragraph.text().split())
            if (re.search(r"hazard ratio|confidence interval|95% CI|median (?:overall|progression)|response rate", text, re.I)
                    and re.search(r"\d", text) and text not in excerpts):
                excerpts.append(text)
                if len(excerpts) == 2:
                    break
    return {"updated":max(dates), "ids":sorted(ids), "body":fragment, "excerpts":excerpts}, False


class ReportFDA:
    def __init__(self, database, online, fetch=download):
        self.cache = Path(database).with_name("radar-fda.sqlite3")
        self.online, self.fetch = online, fetch
        self.catalogs, self.pages = {}, {}
        self.deadline = time.monotonic() + 55

    def read(self, url):
        remaining = self.deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Время запроса FDA истекло.")
        return self.fetch(url, min(12, remaining))

    def saved(self, key):
        if self.cache.exists():
            with closing(sqlite3.connect(self.cache.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)) as db:
                row = db.execute("SELECT payload FROM lookups WHERE key=?", (key,)).fetchone()
                if row:
                    return json.loads(row[0])

    def save(self, key, result):
        with closing(sqlite3.connect(self.cache, timeout=3)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS lookups(key TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("INSERT OR REPLACE INTO lookups VALUES(?,?)", (key, json.dumps(result, ensure_ascii=False)))

    def search(self, nct, aliases, cutoff):
        matches, issues, excluded = {}, [], 0
        names = {" "+words(alias)+" " for alias in aliases if isinstance(alias,str) and len(words(alias)) >= 2}
        for url, label in CATALOGS:
            try:
                if url not in self.catalogs:
                    self.catalogs[url] = index_rows(self.read(url))
                for day, href, title, index_text in self.catalogs[url]:
                    if day <= cutoff and any(name in " "+index_text+" " for name in names):
                        matches[href] = (day, title, label)
            except (OSError, HTTPException, ValueError):
                issues.append("Не удалось проверить каталог «"+label+"».")
        docs = []
        candidates = sorted(matches.items(), key=lambda entry: entry[1][0], reverse=True)
        if len(candidates) > 24:
            issues.append("Поиск ограничен 24 самыми свежими из подходящих публикаций.")
        failures = 0
        for href, (day, title, label) in candidates[:24]:
            try:
                if href not in self.pages:
                    self.pages[href] = self.read(href)
                data, outside = material(self.pages[href], nct, cutoff)
                excluded += int(outside)
                if data:
                    docs.append(dict(data, url=href, title=title, date=day, catalog=label))
            except (OSError, HTTPException, ValueError):
                failures += 1
        if failures:
            issues.append(f"Публикаций не удалось проверить: {failures}.")
        return {"docs":docs, "issues":issues, "excluded":excluded,
                "checked":datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def section(self, nct, digest, name, kind, aliases, cutoff):
        key = json.dumps([1,nct,digest,name,kind,cutoff])
        try:
            saved = self.saved(key)
        except (sqlite3.Error, ValueError, OSError):
            saved = None
        result = saved
        if self.online:
            result = self.search(nct, [name]+aliases, cutoff)
            if result["issues"] and saved:
                current = {d["url"] for d in result["docs"]}
                old = [d for d in saved["docs"] if d["url"] not in current]
                if old:
                    result["docs"].extend(old)
                    result["issues"].append("Включены ранее сохранённые материалы проверки от "+saved["checked"]+".")
            if not result["issues"] or (result["docs"] and not saved):
                try:
                    self.save(key, result)
                except (sqlite3.Error, OSError):
                    result["issues"].append("Копия доступна в этом отчёте. Сохранить локальный кэш не удалось.")
        return render(nct, cutoff, result)


def render(nct, cutoff, result):
    out = [f'<section id="fda-{nct}" class="module"><h3>Материалы FDA по исследованию</h3>']
    if result is None:
        return "".join(out)+"<p>Проверка FDA для этого среза ещё не выполнялась. При создании отчёта включите загрузку FDA.</p></section>"
    out.append("<p>Поиск по названию и синонимам в текущих каталогах онкологических сообщений FDA и Drug Trials Snapshots. "
               f"Привязка по {nct}. Срез: {cutoff}. Проверка (UTC): {escape(result['checked'])}.</p>")
    for issue in result["issues"]:
        out.append("<p>"+escape(issue)+"</p>")
    if result["excluded"]:
        out.append(f"<p>Совпадений NCT вне подтверждённой даты версии: {result['excluded']}. Данные исключены из среза.</p>")
    if not result["docs"]:
        out.append("<p>"+("Проверка неполная." if result["issues"] else "В проверенных каталогах публикация с этим NCT на дату среза не найдена.")+
                   " Отсутствие материала здесь не устанавливает регистрационный статус препарата.</p>")
    for doc in result["docs"]:
        out.append('<h4>'+escape(doc["title"])+'</h4><p>'+escape(doc["catalog"])+' · Дата в каталоге: '+escape(doc["date"])+
                   ' · Версия страницы FDA: '+escape(doc["updated"])+
                   ' · <a target="_blank" rel="noopener noreferrer" href="'+escape(doc["url"],quote=True)+'">Оригинал FDA</a></p>')
        if len(doc["ids"])>1:
            out.append("<p>FDA упоминает несколько исследований: "+escape(", ".join(doc["ids"]))+
                       ". Сверьте группу и исследование для каждого показателя.</p>")
        if doc.get("excerpts"):
            out.append("<p><b>Статистические показатели в формулировке FDA</b> · Фрагменты публикации; группы и схемы лечения указаны в оригинале.</p>")
            out.extend('<blockquote lang="en">'+escape(text)+'</blockquote>' for text in doc["excerpts"])
        out.append('<details><summary>Открыть текст и таблицы публикации FDA</summary><div lang="en">'+doc["body"]+'</div></details>')
    return "".join(out)+"</section>"
