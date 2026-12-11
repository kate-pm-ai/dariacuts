#!/usr/bin/env python3
"""Сборка страниц dariacuts.com под устройство сайта Алексея.

Вход:  pages/*.html (согласованные страницы как есть) + site.json.
Выход: docs/  - предпросмотр на GitHub Pages (noindex, пути с приставкой /dariacuts)
       dist/  - архив для Алексея (пути от корня сайта, без noindex) + zip

Стандарт Алексея (иконки, шрифты, @font-face) берется дословно с живой главной
и хранится в tools/standard/. Обновить: build.py --refresh-standard
"""
import base64, hashlib, html, io, json, re, shutil, sys, urllib.request, zipfile
from datetime import date
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
STD = ROOT / "tools" / "standard"
CFG = json.loads((ROOT / "site.json").read_text())
AVIF_QUALITY = 55

GOOGLE_FONTS_RE = re.compile(
    r'[ \t]*<link[^>]*(?:fonts\.googleapis\.com|fonts\.gstatic\.com)[^>]*>\s*\n?')
ROBOTS_RE = re.compile(r'[ \t]*<meta name="robots" content="[^"]*">\s*\n?')
DATA_IMG_RE = re.compile(r'<img\b[^>]*?\ssrc="data:image/[a-z+]+;base64,([^"]+)"[^>]*>')
LOCAL_IMG_RE = re.compile(r'<img\b[^>]*?\ssrc="img/([^"]+)"[^>]*>')
BUILT_IMG_RE = re.compile(r'/assets/images/([^"\')]+)')


def refresh_standard():
    live = urllib.request.urlopen(CFG["site"] + "/").read().decode()
    head = live.split("</head>")[0]
    start = head.index('<link rel="icon" type="image/x-icon"')
    # блок иконок как на живой главной: Алексей убрал site.webmanifest (браузер предлагал «открыть как приложение»)
    end = head.index(">", head.index('name="apple-mobile-web-app-title"')) + 1
    icons = head[start:end]
    p1 = head.index('rel="preload"')
    p1 = head.rindex("<link", 0, p1)
    p2 = head.index(">", head.index('rel="preload"', head.index('rel="preload"') + 1)) + 1
    preload = head[p1:p2]
    faces = re.findall(r"@font-face\s*{[^}]*}", live)
    STD.mkdir(parents=True, exist_ok=True)
    (STD / "icons.html").write_text(icons + "\n")
    (STD / "preload.html").write_text(preload + "\n")
    (STD / "font-face.css").write_text("\n".join(faces) + "\n")
    print(f"стандарт обновлен: иконки, preload, {len(faces)} @font-face")


def head_block():
    icons = (STD / "icons.html").read_text().strip()
    preload = (STD / "preload.html").read_text().strip()
    faces = (STD / "font-face.css").read_text().strip()
    return f"{icons}\n{preload}\n<style>\n{faces}\n</style>\n"


def service_schema(out, page):
    live = json.loads(re.search(r"<script[^>]*>(.*)</script>", (STD / "home-schema.html").read_text(), re.S).group(1))
    live_service = next(o for o in live["@graph"] if o["@type"] == "ProfessionalService")
    blocks = list(re.finditer(r'<script type="application/ld\+json">(.*?)</script>', out, re.S))
    old_ps = next((json.loads(m.group(1)) for m in blocks if '"ProfessionalService"' in m.group(1)), None)
    drop = [m for m in blocks if re.search(r'"@type"\s*:\s*"(Person|ProfessionalService)"', m.group(1))]
    if not old_ps or not drop:
        return out
    svc = {"@context": "https://schema.org", "@type": "Service",
           "name": old_ps["name"], "serviceType": old_ps.get("serviceType"),
           "url": page["url"], "description": old_ps["description"],
           "provider": {"@id": live_service["@id"]},
           "areaServed": live_service["areaServed"]}
    svc = {k: v for k, v in svc.items() if v}
    block = '<script type="application/ld+json">' + json.dumps(svc, ensure_ascii=False) + "</script>"
    first = drop[0]
    for m in reversed(drop[1:]):
        out = out[:m.start()] + out[m.end():]
    return out[:first.start()] + block + out[first.end():]


def home_schema(out):
    live_block = (STD / "home-schema.html").read_text().strip()
    blocks = list(re.finditer(r'<script type="application/ld\+json">(.*?)</script>', out, re.S))
    drop = [m for m in blocks if re.search(r'"@type"\s*:\s*"(Person|ProfessionalService)"', m.group(1))]
    if not drop:
        return out
    first = drop[0]
    for m in reversed(drop[1:]):
        out = out[:m.start()] + out[m.end():]
    return out[:first.start()] + live_block + out[first.end():]


def link_services(out):
    live = {"/" + p["slug"] + "/": p for p in CFG["pages"] if p["slug"]}
    norm = lambda u: "/" + u.strip("/") + "/" if u.strip("/") else ""

    def panel(m):
        inner = m.group(2)
        def item(s):
            u = norm(s.group(1))
            return f'<a href="{u}">{s.group(2)}</a>' if u in live else ""
        return m.group(1) + re.sub(r'<span data-future-url="([^"]*)">(.*?)</span>', item, inner) + m.group(3)
    out = re.sub(r'(<div class="services-menu-panel">)(.*?)(</div>)', panel, out, flags=re.S)

    def card(m):
        u = norm(m.group(2))
        if u not in live:
            return m.group(0)
        title = re.search(r"<h3>(.*?)</h3>", m.group(3), re.S)
        label = html.escape(re.sub("<[^>]+>", "", title.group(1)) if title else "Service", quote=True)
        return f'{m.group(1)}{m.group(3)}<a class="service-link" href="{u}" aria-label="{label}"></a></article>'
    out = re.sub(r'(<article class="service" data-future-url="([^"]*)">)(.*?)</article>', card, out, flags=re.S)

    css = (".service{position:relative}.service-link{position:absolute;inset:0;border-radius:inherit;z-index:1}"
           ".service:has(.service-link){cursor:pointer;transition:transform .2s ease,box-shadow .2s ease}"
           ".service:has(.service-link):hover{transform:translateY(-3px);box-shadow:0 8px 20px #0002}")
    js = ("<script>document.addEventListener('click',function(e){document.querySelectorAll('details.services-menu[open]')"
          ".forEach(function(d){if(!d.contains(e.target))d.removeAttribute('open')})});"
          "document.addEventListener('keydown',function(e){if(e.key==='Escape')document.querySelectorAll('details.services-menu[open]')"
          ".forEach(function(d){d.removeAttribute('open')})});</script>\n")
    cut = out.index("</head>")
    out = out[:cut] + "<style>" + css + "</style>\n" + out[cut:]
    cut = out.rindex("</body>")
    return out[:cut] + js + out[cut:]


def render_reviews(out, page_id):
    reviews = json.loads((ROOT / "reviews.json").read_text())
    start = out.find('<div class="reviews"')
    if start < 0:
        return out
    open_end = out.index(">", start) + 1
    close = out.index("</article></div>", open_end) + len("</article>")
    cards = []
    for r in reviews:
        e = html.escape
        role = f"<span>{e(r['role'])}</span>" if r.get("role") else ""
        cards.append(f'<article class="review"><h3>{e(r["title"])}</h3>'
                     f'<blockquote>“{"<br>".join(e(x, quote=False) for x in r["quote"].split(chr(10)))}”</blockquote>'
                     f'<cite>{e(r["name"])}{role}</cite></article>')
    out = out[:open_end] + "".join(cards) + out[close:]
    rv_css = (".review blockquote{font-family:var(--font-body);font-weight:600;font-size:clamp(17px,1.5vw,21px);"
              "line-height:1.6;max-width:880px}.review cite{margin-top:var(--s4)}")
    if len(reviews) >= 2:  # слайдер: одна широкая карточка за раз + точки
        out = out.replace('<div class="reviews"', '<div class="reviews reviews--slider"', 1)
        dots = '<div class="review-dots" role="tablist" aria-label="Choose review"></div>'
        end = out.index("</article></div>", out.index('<div class="reviews reviews--slider"')) + len("</article></div>")
        out = out[:end] + dots + out[end:]
        rv_css += (".reviews.reviews--slider{grid-auto-flow:column;grid-auto-columns:100%;align-items:start;gap:var(--s5)}"
                   ".reviews--slider .review{min-height:0;padding:var(--s6) clamp(24px,4vw,56px)}"
                   ".reviews.reviews--slider{overflow-y:hidden;scrollbar-width:none;padding-bottom:2px;align-items:stretch}"
                   ".reviews--slider .review{justify-content:center}"
                   ".reviews--slider::-webkit-scrollbar{display:none}"
                   ".review-dots{display:flex;justify-content:center;gap:10px;margin-top:var(--s5)}"
                   ".review-dots button{width:10px;height:10px;padding:0;border-radius:50%;border:1px solid var(--c-ink);"
                   "background:transparent;cursor:pointer}.review-dots button[aria-selected=true]{background:var(--c-ink)}")
        js = """<script>(function(){const t=document.querySelector('.reviews--slider'),d=document.querySelector('.review-dots');
if(!t||!d)return;const cards=[...t.querySelectorAll('.review')];
cards.forEach((c,i)=>{const b=document.createElement('button');b.type='button';b.setAttribute('role','tab');
b.setAttribute('aria-label','Review '+(i+1));b.addEventListener('click',()=>t.scrollTo({left:c.offsetLeft-t.offsetLeft,behavior:'smooth'}));d.appendChild(b)});
const sync=()=>{const step=(cards[1]?cards[1].offsetLeft-cards[0].offsetLeft:cards[0].offsetWidth)||1;const i=Math.round(t.scrollLeft/step);[...d.children].forEach((b,j)=>b.setAttribute('aria-selected',String(j===i)))};
t.addEventListener('scroll',()=>requestAnimationFrame(sync),{passive:true});sync();})();</script>\n"""
        cut = out.rindex("</body>")
        out = out[:cut] + js + out[cut:]
    cut = out.index("</head>")
    out = out[:cut] + "<style>" + rv_css + "</style>\n" + out[cut:]
    if len(reviews) < 2:  # один отзыв: без стрелок, широкой цитатой
        out = re.sub(r'<div class="review-controls"[^>]*>.*?</div>', "", out, count=1, flags=re.S)
        out = out.replace('<div class="reviews"', '<div class="reviews reviews--single"', 1)
        css = (".reviews.reviews--single{grid-auto-flow:row;grid-auto-columns:auto;grid-template-columns:1fr;overflow:visible}"
               ".reviews.reviews--single .review{min-height:0;max-width:none;padding:var(--s6) clamp(24px,4vw,56px)}"
               ".reviews.reviews--single .review blockquote{font-family:var(--font-body);font-weight:600;"
               "font-size:clamp(18px,1.6vw,22px);line-height:1.6;max-width:880px}")
        cut = out.index("</head>")
        out = out[:cut] + "<style>" + css + "</style>\n" + out[cut:]
    return out


def label_of(tag, fallback):
    m = re.search(r'\salt="([^"]*)"', tag)
    text = html.unescape(m.group(1)) if m and m.group(1) else fallback
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:50] or fallback


class Images:
    """Пул картинок работ: одинаковые байты -> один файл."""

    def __init__(self):
        self.by_hash, self.files = {}, {}

    def add(self, raw, label):
        h = hashlib.sha1(raw).hexdigest()
        if h in self.by_hash:
            return self.by_hash[h]
        name = CFG["image_prefix"] + label
        n, base = 2, name
        while name + ".avif" in self.files:
            name, n = f"{base}-{n}", n + 1
        img = Image.open(io.BytesIO(raw))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "AVIF", quality=AVIF_QUALITY)
        fname = name + ".avif"
        self.files[fname] = buf.getvalue()
        self.by_hash[h] = fname
        return fname


def transform(page, src_html, images):
    out = src_html
    # 1. шрифты Google -> стандарт Алексея (иконки, preload, @font-face)
    first = GOOGLE_FONTS_RE.search(out)
    if not first:
        raise SystemExit(f"{page['id']}: не найдены строки Google Fonts")
    out = out[:first.start()] + "__HEAD_BLOCK__\n" + out[first.start():]
    out = GOOGLE_FONTS_RE.sub("", out).replace("__HEAD_BLOCK__\n", head_block(), 1)

    # 1а. кнопка «наверх» как на живом сайте (tools/standard/back-to-top.html)
    if 'id="backToTop"' not in out:
        snippet = (STD / "back-to-top.html").read_text()
        cut = out.rindex("</body>")
        out = out[:cut] + snippet + out[cut:]

    # 1е. ссылка «Open original video» под плеером не нужна: заголовок в плеере и так ведет на оригинал
    if 'id="video-original"' in out and "#video-original{display:none" not in out:
        cut = out.index("</head>")
        out = out[:cut] + "<style>#video-original{display:none!important}</style>\n" + out[cut:]

    # 1ж. меню Services: только готовые страницы, ссылками; карточки готовых услуг кликабельны; меню закрывается по клику мимо
    out = link_services(out)

    # 1б. отзывы: только настоящие, из reviews.json (одинаково на всех страницах)
    out = render_reviews(out, page["id"])

    # 1в. YouTube как на главной и живом сайте: www.youtube.com/embed (nocookie не видит вход и чаще просит «не бот»)
    out = out.replace("https://www.youtube-nocookie.com/embed/", "https://www.youtube.com/embed/")

    # 1г'. страницы услуг: Service с provider -> #service главной (Алексей); Person не дублируем; FAQ как есть
    if page["slug"]:
        out = service_schema(out, page)

    # 1г. главная: микроразметка Person + ProfessionalService как у Алексея на живой главной (дословно), FAQPage наш
    if page["id"] == "home":
        out = home_schema(out)

    # 2. картинка для соцсетей
    og = CFG["og_image"]
    out = re.sub(r'(<meta property="og:image" content=")[^"]*(")', rf"\g<1>{og}\2", out)
    out = re.sub(r'("image"\s*:\s*")https://dariacuts\.com/images/og-cover\.jpg(")', rf"\g<1>{og}\2", out)
    if 'name="twitter:image"' not in out:
        out = re.sub(r'(<meta name="twitter:description"[^>]*>)',
                     rf'\1\n  <meta name="twitter:image" content="{og}" />', out, count=1)
    else:
        out = re.sub(r'(<meta name="twitter:image" content=")[^"]*(")', rf"\g<1>{og}\2", out)

    # 3. адрес страницы
    url = page["url"]
    out = re.sub(r'(<link rel="canonical" href=")[^"]*(")', rf"\g<1>{url}\2", out)
    out = re.sub(r'(<meta property="og:url" content=")[^"]*(")', rf"\g<1>{url}\2", out)
    # тот же адрес везде, включая микроразметку: вариант со слэшем на конце -> адрес из site.json
    for p in CFG["pages"]:
        if p["slug"]:
            for variant in (f'{CFG["site"]}/{p["slug"]}/', f'{CFG["site"]}/{p["slug"]}'):
                out = re.sub(re.escape(variant) + r'(?=["\s<])', p["url"], out)

    # 4. картинки работ: base64 и img/ -> /assets/images/*.avif
    def sub_data(m):
        raw = base64.b64decode(m.group(1))
        fname = images.add(raw, label_of(m.group(0), page["id"]))
        tag = m.group(0)
        s = tag.index('src="') + 5
        e = tag.index('"', s)
        return tag[:s] + "/assets/images/" + fname + tag[e:]

    out = DATA_IMG_RE.sub(sub_data, out)

    def sub_local(m):
        path = ROOT / Path(page["src"]).parent / "img" / m.group(1)
        fname = images.add(path.read_bytes(), label_of(m.group(0), Path(m.group(1)).stem))
        return m.group(0).replace(f'src="img/{m.group(1)}"', f'src="/assets/images/{fname}"')

    out = LOCAL_IMG_RE.sub(sub_local, out)
    # крошечная svg-текстура фона в CSS (data:image/svg+xml, без base64) - часть дизайна, остается
    if re.search(r"data:image/[a-z+]+;base64", out):
        raise SystemExit(f"{page['id']}: осталась зашитая base64-картинка вне тегов img, нужен разбор руками")
    return out


def with_prefix(text, prefix):
    text = re.sub(r'((?:src|href)=")/(?!/)', rf"\1{prefix}/", text)
    return re.sub(r"(url\(['\"]?)/(?!/)", rf"\1{prefix}/", text)


# Плашка для клиентки только на витрине: временная иллюстрация -> «здесь будет ваше видео».
# Метку ставит assemble.py (TEMP_ART); в архив для сайта плашка не попадает, check.py это сверяет.
TEMP_ART_RE = re.compile(r'(<!-- ВРЕМЕННО: иллюстрация вместо видео.*?-->)(<img\b[^>]*>)', re.S)
PREVIEW_BADGE = ('<span data-preview-only style="position:absolute;top:12px;left:12px;z-index:2;max-width:calc(100% - 24px);'
                 'background:#f6c344;color:#2c3628;border:2px dashed #2c3628;border-radius:10px;padding:6px 10px;'
                 'font:800 13px/1.3 Nunito,Arial,sans-serif;text-align:left">Здесь будет ваше ИИ-видео'
                 '<span style="display:block;font-weight:600;font-size:11px">сейчас временная иллюстрация</span></span>')


def preview_badges(text):
    return TEMP_ART_RE.sub(lambda m: m.group(1) + '<div data-preview-only style="position:relative;width:100%;height:100%">'
                           + m.group(2) + PREVIEW_BADGE + "</div>", text)


# Витрина показывает страницу в рамке, а WhatsApp, Instagram, LinkedIn запрещают открываться внутри чужой рамки:
# клик давал пустой зеленый экран (инцидент 18.11.2026). На витрине внешние ссылки без target открываются в новой вкладке.
# В архиве для сайта ссылки как у Алексея, без target; check.py это сверяет.
PREVIEW_TARGET = '<a data-preview-target target="_blank" rel="noopener" '


def preview_external_targets(text):
    def fix(m):
        tag = m.group(0)
        if " target=" in tag or "kate-pm-ai.github.io" in tag:
            return tag
        return PREVIEW_TARGET + tag[3:] if " rel=" not in tag else '<a data-preview-target target="_blank" ' + tag[3:]
    return re.sub(r'<a\s[^>]*href="https?://[^"]+"[^>]*>', fix, text)


def out_path(base, page):
    return base / page["slug"] / "index.html" if page["slug"] else base / "index.html"


def build_viewer(docs):
    """Витрина: вкладки по всем страницам + переключатель компьютер/телефон."""
    tpl = (ROOT / "tools" / "viewer.html").read_text()
    pre = CFG["preview_prefix"]
    # во вкладках только текущая партия: у согласованных страниц в site.json "preview": false
    shown = [p for p in CFG["pages"] if p.get("preview", True)]
    nav = "".join(f'<button data-page="{p["id"]}">{html.escape(p["tab"])}</button>' for p in shown)
    js = json.dumps({p["id"]: {"label": p["label"], "src": f'{pre}/{p["slug"] + "/" if p["slug"] else ""}'}
                     for p in shown}, ensure_ascii=False)
    a = tpl.index('<nav class="pages" aria-label="Страницы">') + len('<nav class="pages" aria-label="Страницы">')
    tpl = tpl[:a] + nav + tpl[tpl.index("</nav>", a):]
    a = tpl.index("const pages=") + len("const pages=")
    tpl = tpl[:a] + js + tpl[tpl.index(";const stage", a):]
    (docs / "preview").mkdir(parents=True, exist_ok=True)
    (docs / "preview" / "index.html").write_text(tpl)


def main():
    if "--refresh-standard" in sys.argv or not (STD / "icons.html").exists():
        refresh_standard()
    images = Images()
    built = {p["id"]: transform(p, (ROOT / p["src"]).read_text(), images) for p in CFG["pages"]}

    stamp = date.today().isoformat()
    docs = ROOT / "docs"
    dist = ROOT / "dist" / f"dariacuts-pages-{stamp}"
    for d in (docs, dist):
        if d.exists():
            shutil.rmtree(d)  # оба каталога целиком генерируются этим скриптом
    for page in CFG["pages"]:
        prod = built[page["id"]]
        archive = out_path(dist, page)
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_text(ROBOTS_RE.sub("", prod, count=1))
        prev = out_path(docs, page)
        prev.parent.mkdir(parents=True, exist_ok=True)
        prev.write_text(with_prefix(preview_external_targets(preview_badges(prod)), CFG["preview_prefix"]))
    for base in (dist, docs):
        (base / "assets" / "images").mkdir(parents=True, exist_ok=True)
        for fname, data in images.files.items():
            (base / "assets" / "images" / fname).write_bytes(data)
    shutil.copytree(ROOT / "vendor", docs, dirs_exist_ok=True)
    (docs / ".nojekyll").write_text("")
    build_viewer(docs)
    # Standalone preview batches are published on Pages and kept out of the site archive.
    shutil.copytree(ROOT / "preview-batches", docs / "preview", dirs_exist_ok=True)

    readme = (ROOT / "tools" / "README-alexey.txt").read_text()
    pages_list = "\n".join(f"  {p['url']}  ->  {out_path(Path(''), p)}" for p in CFG["pages"])
    imgs = "\n".join(f"  assets/images/{f}" for f in sorted(images.files))
    (dist / "README.txt").write_text(readme.format(pages=pages_list, images=imgs))
    zpath = dist.with_suffix(".zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dist.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(dist))

    # Отдельный дельта-пакет для Алексея: только текущие шесть страниц и нужные им изображения.
    delivery_pages = [p for p in CFG["pages"] if p.get("preview", True)]
    delta = ROOT / "dist" / f"dariacuts-six-pages-{stamp}"
    if delta.exists():
        shutil.rmtree(delta)  # каталог целиком генерируется этим скриптом
    delivery_images = set()
    for page in delivery_pages:
        prod = ROBOTS_RE.sub("", built[page["id"]], count=1)
        target = out_path(delta, page)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(prod)
        delivery_images.update(BUILT_IMG_RE.findall(prod))
    image_dir = delta / "assets" / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    for fname in sorted(delivery_images):
        if fname in images.files:
            (image_dir / fname).write_bytes(images.files[fname])
    delta_pages = "\n".join(f"  {p['url']}  ->  {out_path(Path(''), p)}" for p in delivery_pages)
    delta_images = "\n".join(f"  assets/images/{f}" for f in sorted(delivery_images) if f in images.files)
    delta_readme = (ROOT / "tools" / "README-alexey-six-pages.txt").read_text()
    (delta / "README.txt").write_text(delta_readme.format(pages=delta_pages, images=delta_images))
    delta_zip = delta.with_suffix(".zip")
    with zipfile.ZipFile(delta_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(delta.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(delta))
    print(f"страниц: {len(built)}, картинок: {len(images.files)}")
    print(f"предпросмотр: {docs}\nполный архив: {zpath}\nархив шести страниц: {delta_zip}")


if __name__ == "__main__":
    main()
