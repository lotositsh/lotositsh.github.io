#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
admin.py - мини-админка для статического сайта (как WordPress, только локально).

Положите рядом с index.html и запустите:   python admin.py
Откроется http://localhost:8000/ - форма, предпросмотр и кнопка "Опубликовать".

Что делает "Опубликовать":
  1. создаёт <рубрика>/<имя>.html по шаблону сайта;
  2. добавляет карточку первой в index.html и в страницу рубрики (it.html, live.html ...);
  3. сохраняет копии изменяемых списков в папку _backup/.
Только стандартная библиотека Python 3.8+. Сервер слушает только 127.0.0.1.

Редактирование существующих статей (переключатель "Редактировать" сверху):
  - список статей берётся из папок всех рубрик (<рубрика>/*.html), есть поиск по названию;
  - "чистая" статья (то, что админка умеет собирать сама) открывается как обычный текст;
  - нестандартная статья открывается как сырой HTML (тело между <h1> и <footer>);
  - кнопка "Весь файл" открывает файл целиком (если структура совсем нестандартная - автоматически);
  - сохранение правит только то, что изменили: меняются изменённые мета-теги, заголовок, тело
    и карточки в index.html и странице рубрики (порядок карточек, год в подвале, имя файла
    и рубрика не меняются);
  - перед записью копия статьи и списков кладётся в _backup/<время>/.

Картинки:
  - кнопка "Картинка" копирует файл в <рубрика>/img/ (it/img, live/img, other/img, game/img)
    и вставляет в текст блок с <img src="img/имя">;
  - кнопка "Обзор..." у обложки копирует файл в общую папку img/.

Разметка текста:
  - каждая строка текста оборачивается в свой <p> (новая строка = новый <p>);
  - строка "## Заголовок" -> <h2>;
  - блок кода между строками ''' и ''' (или ``` и ```) -> <pre class="code"> + кнопка Copy;
  - строка, которая начинается с блочного тега (<img>, <ul>, <table>, <div> ...), остаётся как есть
    вместе со следующими строками до первой пустой строки;
  - внутри строки можно <a>, <b>, <i>, <code>, <br>, <img>; остальные < и & экранируются.
"""
import base64
import datetime
import html
import json
import mimetypes
import re
import os
import shutil
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
SITE = 'https://lotositsh.github.io'
SECTIONS = {'it': 'it.html', 'live': 'live.html', 'other': 'other.html', 'game': 'game.html',
            'zen': 'zen.html', 'soft': 'soft.html', 'apk': 'apk.html', 'w': 'w.html'}
ALLOWED_HOSTS = set()


# ---------------------------------------------------------------- файлы
def read(path):
    with open(path, encoding='utf-8', newline='') as f:
        return f.read()


def write(path, text):
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def nl_of(text):
    return '\r\n' if '\r\n' in text else '\n'


# ---------------------------------------------------------------- текст -> html
INLINE_TAG = re.compile(r'(</?(?:a|b|i|u|em|strong|code|kbd|br|span|small|sup|sub|img)\b[^<>]*>)', re.I)
BLOCK_START = re.compile(r'^<(?:p|div|ul|ol|table|h[1-6]|pre|img|iframe|blockquote|details|figure|hr|center|video|button|br)\b', re.I)


def esc_text(s):
    return re.sub(r'&(?!#?\w+;)', '&amp;', s).replace('<', '&lt;').replace('>', '&gt;')


def inline(s):
    parts = INLINE_TAG.split(s)
    return ''.join(p if i % 2 else esc_text(p) for i, p in enumerate(parts))


def code_block(lines, n):
    body = html.escape('\n'.join(lines).strip('\n'), quote=False)
    return ('<pre class="code">%s</pre>\n'
            '<button class="copy-button" onclick="copyCode(%d)">Copy</button>' % (body, n))


def render(text):
    out, raw, code, n = [], [], None, 0

    def flush():
        if raw:
            out.append('\n'.join(raw).strip())
            del raw[:]

    for line in text.replace('\r\n', '\n').split('\n'):
        st = line.strip()
        if code is not None:
            if st == "'''" or st == '```':
                n += 1
                out.append(code_block(code, n))
                code = None
            else:
                code.append(line.rstrip())
            continue
        if st == "'''" or st.startswith('```'):
            flush()
            code = []
        elif not st:
            flush()
        elif raw:                      # внутри HTML-блока (<ul>, <div> ...) до пустой строки
            raw.append(line.rstrip())
        elif re.match(r'^##\s+\S', st):
            out.append('<h2>%s</h2>' % inline(st[2:].strip()))
        elif BLOCK_START.match(st):    # строка начинается с блочного тега - оставляем как есть
            raw.append(line.rstrip())
        else:                          # обычная строка -> свой <p>
            out.append('<p>' + inline(st) + '</p>')
    flush()
    if code is not None:
        out.append(code_block(code, n + 1))
    return '\n\n'.join(out)


# ---------------------------------------------------------------- теги
def norm_tags(s):
    """'#Elden Ring #gamepad' -> ['elden-ring', 'gamepad']"""
    s = (s or '').strip()
    if '#' in s:
        parts = s.split('#')
    elif ',' in s:
        parts = s.split(',')
    else:
        parts = s.split()
    res = []
    for p in parts:
        t = re.sub(r'[^\w\- ]', '', p.strip().lower())
        t = re.sub(r'\s+', '-', t.strip())
        if t and t not in res:
            res.append(t)
    return res


def known_tags():
    counts = {}
    for f in ROOT.glob('*.html'):
        try:
            s = read(f)
        except (OSError, UnicodeDecodeError):
            continue
        for m in re.finditer(r'<p>\s*((?:#[^\s#<]+\s*)+)</p>', s):
            for t in re.findall(r'#([^\s#<]+)', m.group(1)):
                counts[t.lower()] = counts.get(t.lower(), 0) + 1
    return sorted(counts.items(), key=lambda x: (-x[1], x[0]))


# ---------------------------------------------------------------- шаблон страницы
NAV = ''.join('    <a href="../%s">%s</a>\n' % (h, t) for h, t in [
    ('index.html', 'HOME'), ('zen.html', 'ZEN'), ('it.html', 'IT'), ('soft.html', 'SOFT'),
    ('apk.html', 'APK'), ('live.html', 'LIVE'), ('game.html', 'GAME'), ('other.html', 'OTHER'),
    ('w.html', 'W'), ('about.html', 'CONTACT')])

PAGE = '''<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<link rel="stylesheet" href="../css/text.css">
<script src="../css/script.js"></script>
<link rel="icon" type="image/png" sizes="192x192" href="../img/favicon.png">
<meta name="viewport" content="width=device-width, initial-scale=1">

<!-- Primary Meta Tags -->
<title>@@TITLE@@</title>
<meta name="title" content="@@TITLE@@" />
<meta name="description" content="@@DESC@@" />
<meta name="keywords" content="@@KEYS@@">

<!-- Open Graph / Facebook -->
<meta property="og:type" content="article" />
<meta property="og:title" content="@@TITLE@@" />
<meta property="og:description" content="@@DESC@@" />
@@OGIMG@@
<!-- Twitter -->
<meta property="twitter:card" content="@@CARD@@" />
<meta property="twitter:title" content="@@TITLE@@" />
<meta property="twitter:description" content="@@DESC@@" />
@@TWIMG@@
</head>

<body>
<div class="size1">
  <div class="header">
    <h2>DzenIT</h2>
  </div>
  <div class="topnav">
@@NAV@@    <a href="#" id="searchLink">SEARCH</a>
    <script>
      document.getElementById('searchLink').addEventListener('click', function(event) {
        event.preventDefault(); // Prevent the default behavior of the link
        var searchBox = document.getElementById('searchBox');
        if (searchBox.style.display === 'none' || searchBox.style.display === '') {
          searchBox.style.display = 'block';
        } else {
          searchBox.style.display = 'none';
        }
      });
    </script>

    <div id="searchBox" style="display: none;">
<table border="0" cellpadding="0" cellspacing="0">
<tr>
<td colspan="2" style="font-family: Arial, Helvetica, sans-serif; font-size: 7.5pt;">
<form accept-charset="utf-8" action="https://search.freefind.com/find.html" method="get" style="margin:0px; margin-top:4px;" target="_blank">
<input name="si" type="hidden" value="41025751"/>
<input name="pid" type="hidden" value="r"/>
<input name="n" type="hidden" value="0"/>
<input name="_charset_" type="hidden" value=""/>
<input name="bcd" type="hidden" value="&divide;"/>
<input name="query" size="15" type="text"/>
<input type="submit" value="search"/>
</form>
</td>
</tr>
<tr>
</tr>
</table>
    </div>
  </div>
  <a href="#top" class="scroll-to-top">Up</a>
  <center><h1>@@TITLE@@</h1></center>

@@CONTENT@@

<br><br><br><footer>lotositsh.github.io. All rights reserved. &copy; @@YEAR@@</footer>
</div>
</body>
</html>
'''


def clean(d, key):
    return str(d.get(key) or '').strip()


def build_page(d):
    title, desc = clean(d, 'title') or 'Без названия', clean(d, 'desc')
    img = clean(d, 'image')
    og = tw = ''
    if img:
        url = '%s/img/%s' % (SITE, img)
        og = '<meta property="og:image" content="%s" />\n' % html.escape(url, quote=True)
        tw = '<meta property="twitter:image" content="%s" />\n' % html.escape(url, quote=True)
    values = {
        '@@TITLE@@': html.escape(title, quote=True),
        '@@DESC@@': html.escape(desc or title, quote=True),
        '@@KEYS@@': html.escape(clean(d, 'keys'), quote=True),
        '@@OGIMG@@': og, '@@TWIMG@@': tw,
        '@@CARD@@': 'summary_large_image' if img else 'summary',
        '@@NAV@@': NAV, '@@YEAR@@': str(datetime.date.today().year),
    }
    page = PAGE
    for k, v in values.items():
        page = page.replace(k, v)
    # контент подставляем последним, чтобы @@ внутри текста статьи ничего не ломали
    return page.replace('@@CONTENT@@', render(clean(d, 'text')))


def preview_html(d):
    section = clean(d, 'section') if clean(d, 'section') in SECTIONS else 'it'
    base = '<base href="/%s/">' % section
    if clean(d, 'mode') in ('text', 'html', 'file'):   # редактирование: настоящий файл + правки
        page = edit_page(d)['new']
        m = re.search(r'<head[^>]*>', page, re.I)
        if m:
            return page[:m.end()] + '\n' + base + page[m.end():]
        return base + page
    return build_page(d).replace('<head>', '<head>\n' + base, 1)


# ---------------------------------------------------------------- публикация
def card_html(section, slug, title, en, tags, nl):
    return card_html_href('./%s/%s.html' % (section, slug), title, en, tags, nl)


def card_html_href(href, title, en, tags, nl):
    lines = ['<div class="card">',
             "<h2><a href='%s'>%s<br>" % (html.escape(href, quote=True), html.escape(title, quote=False)),
             '</a></h2>']
    if en:
        lines.append('<p>%s</p>' % html.escape(en, quote=False))
    if tags:
        lines.append('<p>%s</p>' % ' '.join('#' + t for t in tags))
    lines.append('</div>')
    return nl.join(lines)


def with_card(path, section, slug, title, en, tags):
    s = read(path)
    nl = nl_of(s)
    idx = s.find('<div class="card">')
    if idx == -1:
        raise ValueError('В %s не нашёл ни одной карточки, не знаю, куда вставить.' % path.name)
    card = card_html(section, slug, title, en, tags, nl)
    return s[:idx] + card + nl + nl + s[idx:]


def publish(d):
    section, slug = clean(d, 'section'), clean(d, 'slug')
    title, en = clean(d, 'title'), clean(d, 'en')
    if section not in SECTIONS:
        raise ValueError('Выберите рубрику.')
    if not re.match(r'^[a-z0-9][a-z0-9_-]*$', slug):
        raise ValueError('Имя файла: только латиница в нижнем регистре, цифры, - и _.')
    if not title or not en:
        raise ValueError('Заполните название и название на английском.')
    page = ROOT / section / (slug + '.html')
    if page.exists():
        raise ValueError('Файл %s/%s.html уже существует, ничего не записано.' % (section, slug))
    tags = norm_tags(clean(d, 'tags'))
    known = {t for t, _ in known_tags()}
    lists = ['index.html', SECTIONS[section]]
    new_lists = {}
    for name in lists:  # сначала считаем всё в памяти, чтобы не оставить сайт наполовину изменённым
        new_lists[name] = with_card(ROOT / name, section, slug, title, en, tags)
    backup = ROOT / '_backup' / datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup.mkdir(parents=True)
    for name in lists:
        shutil.copy2(str(ROOT / name), str(backup / name))
    page.parent.mkdir(exist_ok=True)
    nl = nl_of(new_lists['index.html'])
    write(page, build_page(d).replace('\r\n', '\n').replace('\n', nl))
    for name in lists:
        write(ROOT / name, new_lists[name])
    return {
        'ok': True, 'page': '%s/%s.html' % (section, slug), 'url': '/%s/%s.html' % (section, slug),
        'lists': lists, 'backup': '_backup/' + backup.name,
        'new_tags': [t for t in tags if t not in known],
        'bad_tags': [t for t in tags if not re.match(r'^[a-z0-9_-]+$', t)],
    }


IMG_EXT = 'webp|png|jpe?g|gif|svg'
MAX_UPLOAD = 50 * 1024 * 1024


def upload(d):
    """Сохраняет файл (data URL от браузера): в <рубрика>/img/, а без рубрики - в общую img/.
    По умолчанию только картинки; с флагом files - любые файлы."""
    section = clean(d, 'section')
    if section and section not in SECTIONS:
        raise ValueError('Выберите рубрику.')
    anyfile = bool(d.get('files'))
    if anyfile:   # любой файл; расширение оставляем, если оно из латинских букв и цифр
        m = re.match(r'^(.*?)(?:\.([a-z0-9]{1,12}))?$', clean(d, 'name').lower(), re.S)
    else:
        m = re.match(r'^(.*)\.(%s)$' % IMG_EXT, clean(d, 'name').lower())
    if not m:
        raise ValueError('Нужна картинка: webp, png, jpg, gif или svg.')
    stem = re.sub(r'[^a-z0-9]+', '-', m.group(1)).strip('-') or ('file' if anyfile else 'image')
    ext = m.group(2) or ''
    dot = '.' + ext if ext else ''
    data = re.match(r'^data:[^;,]*;base64,(.+)$', clean(d, 'data'), re.S)
    if not data:
        raise ValueError('Не удалось прочитать файл.')
    if len(data.group(1)) * 3 // 4 > MAX_UPLOAD:
        raise ValueError('Файл больше %d МБ.' % (MAX_UPLOAD // 1024 // 1024))
    folder = ROOT / section / 'img' if section else ROOT / 'img'
    folder.mkdir(parents=True, exist_ok=True)
    target, i = folder / (stem + dot), 2
    while target.exists():  # не перезаписываем: image.png -> image-2.png
        target = folder / ('%s-%d%s' % (stem, i, dot))
        i += 1
    target.write_bytes(base64.b64decode(data.group(1)))
    return {'ok': True, 'name': target.name}


# ---------------------------------------------------------------- редактирование
SLUG_ANY = re.compile(r'^[^/\\:*?"<>|\x00-\x1f]+$')
H1_RE = re.compile(r'(<h1[^>]*>)(.*?)(</h1>)', re.S | re.I)
CODE_RE = re.compile(r'<pre class="code">(.*?)</pre>\s*<button class="copy-button" onclick="copyCode\(\d+\)">Copy</button>', re.S)
H2_RE = re.compile(r'<h2>(.*?)</h2>[ \t]*(?=\n|$)')
P_RE = re.compile(r'<p>([^\n]*?)</p>[ \t]*(?=\n|$)')
CARD_RE = re.compile(r'<div class="card">.*?</div>', re.S)


def article_path(section, slug):
    if section not in SECTIONS:
        raise ValueError('Неизвестная рубрика.')
    if not SLUG_ANY.match(slug) or slug.startswith('.') or slug.endswith('.'):
        raise ValueError('Недопустимое имя файла.')
    folder = (ROOT / section).resolve()
    path = (folder / (slug + '.html')).resolve()
    if path.parent != folder or not path.is_file():
        raise ValueError('Статья %s/%s.html не найдена.' % (section, slug))
    return path


def list_articles():
    res = []
    for section in SECTIONS:
        folder = ROOT / section
        if not folder.is_dir():
            continue
        for f in folder.glob('*.html'):
            if f.name.startswith(('.', '_')):
                continue
            try:
                s = read(f)
            except (OSError, UnicodeDecodeError):
                continue
            m = re.search(r'<title>(.*?)</title>', s, re.S | re.I)
            res.append({'section': section, 'slug': f.stem, 'mtime': f.stat().st_mtime,
                        'title': html.unescape(m.group(1)).strip() if m else f.stem})
    res.sort(key=lambda x: -x['mtime'])
    return res


# --- html -> текст (обратное к render)
def untext(s):
    return s.replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')


def uninline(s):
    parts = INLINE_TAG.split(s)
    return ''.join(p if i % 2 else untext(p) for i, p in enumerate(parts))


def body_to_text(body):
    out, pos, n = [], 0, len(body)
    while pos < n:
        if body[pos] in ' \t\r\n':
            pos += 1
            continue
        m = CODE_RE.match(body, pos)
        if m:
            out.append("'''\n%s\n'''" % html.unescape(m.group(1)))
            pos = m.end()
            continue
        m = H2_RE.match(body, pos)
        if m:
            out.append('## ' + uninline(m.group(1)))
            pos = m.end()
            continue
        m = P_RE.match(body, pos)
        if m:
            out.append(uninline(m.group(1)))
            pos = m.end()
            continue
        m = re.compile(r'\n[ \t]*\n').search(body, pos)   # прочий HTML-блок: до пустой строки
        end = m.start() if m else n
        out.append(body[pos:end].strip())
        pos = end
    return '\n\n'.join(out)


def squash(s):
    return '\n'.join(l.strip() for l in s.replace('\r\n', '\n').split('\n') if l.strip())


# --- мета-теги
def meta_re(key):
    return re.compile(r'<meta\s+(?:name|property)\s*=\s*"%s"\s+content\s*=\s*"([^"]*)"[^>]*>' % re.escape(key), re.I)


def get_meta(s, key):
    m = meta_re(key).search(s)
    return html.unescape(m.group(1)) if m else None


def set_meta(s, key, value):
    m = meta_re(key).search(s)
    if not m:
        return s
    return s[:m.start(1)] + html.escape(value, quote=True) + s[m.end(1):]


def set_image(s, img):
    if img and not re.match(r'^https?://', img):
        img = '%s/img/%s' % (SITE, img)
    nl = nl_of(s)
    for key, after in (('og:image', 'og:description'), ('twitter:image', 'twitter:description')):
        m = meta_re(key).search(s)
        if m and img:
            s = s[:m.start(1)] + html.escape(img, quote=True) + s[m.end(1):]
        elif m:                                   # обложку убрали: удаляем тег вместе с переводом строки
            a, b = m.span()
            tail = re.match(r'\r?\n', s[b:])
            s = s[:a] + s[b + (tail.end() if tail else 0):]
        elif img:
            m2 = meta_re(after).search(s)
            if m2:
                tag = '<meta property="%s" content="%s" />' % (key, html.escape(img, quote=True))
                s = s[:m2.end()] + nl + tag + s[m2.end():]
    return set_meta(s, 'twitter:card', 'summary_large_image' if img else 'summary')


def parse_article(s):
    """s - текст файла с переводами строк \\n. Возвращает поля формы и границы тела статьи."""
    m = re.search(r'<title>(.*?)</title>', s, re.S | re.I)
    pref = SITE + '/img/'
    img = get_meta(s, 'og:image') or ''
    d = {'title': html.unescape(m.group(1)).strip() if m else '',
         'desc': get_meta(s, 'description') or '', 'keys': get_meta(s, 'keywords') or '',
         'image': img[len(pref):] if img.startswith(pref) else img,
         'start': None, 'end': None, 'text': '', 'clean': False}
    h = H1_RE.search(s)
    f = s.rfind('<footer')
    if not h or f < h.end():
        return d
    start = h.end()
    m = re.match(r'\s*</center>', s[start:])
    if m:
        start += m.end()
    m = re.search(r'(?:<br\s*/?>\s*){3}$', s[:f])      # <br><br><br> перед подвалом - не часть статьи
    end = m.start() if m else f
    end = max(end, start)
    body = s[start:end]
    text = body_to_text(body)
    d.update(start=start, end=end)
    if squash(render(text)) == squash(body):           # админка соберёт то же самое - "чистая" статья
        d.update(clean=True, text=text)
    else:
        d['text'] = body.strip()
    return d


# --- карточки
def find_card(s, section, slug):
    href = re.compile(r'''href=['"](?:\./|/)?%s/%s\.html['"]''' % (re.escape(section), re.escape(slug)))
    for m in CARD_RE.finditer(s):
        if href.search(m.group(0)):
            return m
    return None


def parse_card(c):
    m = re.search(r'<h2>\s*<a\b[^>]*>(.*?)</a>\s*</h2>', c, re.S)
    title = html.unescape(re.sub(r'<br\s*/?>', '', m.group(1))).strip() if m else ''
    paras = [html.unescape(x.strip()) for x in re.findall(r'<p>(.*?)</p>', c, re.S)]
    tag_ps = [p for p in paras if re.match(r'^(?:#[^\s#]+\s*)+$', p)]
    en = next((p for p in paras if p not in tag_ps), '')
    tags = re.findall(r'#([^\s#]+)', tag_ps[0]) if tag_ps else []
    standard = not re.search(r'<(?!/?(?:div|h2|a|br|p)\b)', c)   # в карточке нет чужой разметки
    return title, en, tags, standard


def load_card(section, slug):
    for name in (SECTIONS[section], 'index.html'):
        p = ROOT / name
        if not p.is_file():
            continue
        m = find_card(read(p), section, slug)
        if m:
            t, en, tags, _ = parse_card(m.group(0))
            return {'title': t, 'en': en, 'tags': tags}
    return None


def tags_str(tags):
    return ' '.join('#' + t for t in tags)


# --- загрузка и сохранение
def load_article(d):
    section, slug = clean(d, 'section'), clean(d, 'slug')
    s = read(article_path(section, slug)).replace('\r\n', '\n')
    cur = parse_article(s)
    if clean(d, 'force') == 'file' or cur['start'] is None:
        mode, text = 'file', s
    else:
        mode, text = ('text' if cur['clean'] else 'html'), cur['text']
    card = load_card(section, slug)
    return {'ok': True, 'mode': mode, 'section': section, 'slug': slug, 'text': text,
            'title': cur['title'], 'desc': cur['desc'], 'keys': cur['keys'], 'image': cur['image'],
            'en': card['en'] if card else '', 'tags': tags_str(card['tags']) if card else '',
            'card': bool(card)}


def edit_page(d):
    """Считает новое содержимое статьи в памяти (на диск ничего не пишет)."""
    section, slug = clean(d, 'section'), clean(d, 'slug')
    path = article_path(section, slug)
    raw = read(path)
    s = raw.replace('\r\n', '\n')
    res = {'path': path, 'nl': nl_of(raw), 'old': s, 'cur': None}
    mode = clean(d, 'mode')
    if mode == 'file':
        res['new'] = str(d.get('text') or '').replace('\r\n', '\n')
        return res
    if mode not in ('text', 'html'):
        raise ValueError('Неизвестный режим редактирования.')
    cur = parse_article(s)
    res['cur'] = cur
    if cur['start'] is None:
        raise ValueError('Не нашёл <h1> и <footer>: откройте статью кнопкой "Весь файл".')
    if mode == 'text' and not cur['clean']:
        raise ValueError('Статью нельзя править как текст, откройте её заново.')
    title = clean(d, 'title')
    if not title:
        raise ValueError('Название не может быть пустым.')
    new = s
    text = str(d.get('text') or '').replace('\r\n', '\n')
    if text.strip() != cur['text'].strip():
        body = render(text.strip()) if mode == 'text' else text.strip()
        new = new[:cur['start']] + '\n\n' + body + '\n\n' + new[cur['end']:]
    if title != cur['title']:
        new = re.sub(r'(<title>)(.*?)(</title>)',
                     lambda m: m.group(1) + html.escape(title, quote=True) + m.group(3),
                     new, count=1, flags=re.S | re.I)
        for key in ('title', 'og:title', 'twitter:title'):
            new = set_meta(new, key, title)
        new = H1_RE.sub(lambda m: m.group(1) + html.escape(title, quote=False) + m.group(3), new, count=1)
    desc = clean(d, 'desc')
    if desc != cur['desc']:
        for key in ('description', 'og:description', 'twitter:description'):
            new = set_meta(new, key, desc or title)
    if clean(d, 'keys') != cur['keys']:
        new = set_meta(new, 'keywords', clean(d, 'keys'))
    if clean(d, 'image') != cur['image']:
        new = set_image(new, clean(d, 'image'))
    res['new'] = new
    return res


def edit_cards(d, cur, notes):
    """Новые тексты index.html и страницы рубрики, если изменились название, англ. название или теги."""
    section, slug = clean(d, 'section'), clean(d, 'slug')
    ref = load_card(section, slug)
    if ref is None:
        notes.append('Карточка статьи в списках не найдена - её не менял.')
        return {}
    title, en, tags = clean(d, 'title'), clean(d, 'en'), clean(d, 'tags')
    title_changed = title != cur['title']
    en_changed = en != ref['en']
    tags_changed = tags != tags_str(ref['tags'])
    if not (title_changed or en_changed or tags_changed):
        return {}
    res = {}
    for name in ('index.html', SECTIONS[section]):
        p = ROOT / name
        if not p.is_file():
            continue
        t = read(p)
        m = find_card(t, section, slug)
        if not m:
            notes.append('В %s карточка не найдена.' % name)
            continue
        ct, cen, ctags, standard = parse_card(m.group(0))
        new = (title if title_changed else ct, en if en_changed else cen,
               norm_tags(tags) if tags_changed else ctags)
        if new == (ct, cen, ctags):
            continue
        if not standard:
            notes.append('Карточка в %s нестандартная - её не менял.' % name)
            continue
        card = card_html(section, slug, new[0], new[1], new[2], nl_of(t))
        res[name] = t[:m.start()] + card + t[m.end():]
    return res


def save_article(d):
    page = edit_page(d)
    section, slug = clean(d, 'section'), clean(d, 'slug')
    notes = []
    lists = edit_cards(d, page['cur'], notes) if page['cur'] else {}
    if page['new'] == page['old'] and not lists:
        return {'ok': True, 'changed': False}
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup, i = ROOT / '_backup' / stamp, 2
    while backup.exists():                      # две правки в одну секунду не затирают копии друг друга
        backup = ROOT / '_backup' / ('%s-%d' % (stamp, i))
        i += 1
    (backup / section).mkdir(parents=True)
    shutil.copy2(str(page['path']), str(backup / section / page['path'].name))
    for name in lists:
        shutil.copy2(str(ROOT / name), str(backup / name))
    if page['new'] != page['old']:
        write(page['path'], page['new'].replace('\n', page['nl']))
    for name, text in lists.items():
        write(ROOT / name, text)
    return {'ok': True, 'changed': True, 'page': '%s/%s.html' % (section, slug),
            'url': '/%s/%s.html' % (section, slug), 'lists': sorted(lists),
            'backup': '_backup/' + backup.name, 'notes': notes}


# ---------------------------------------------------------------- сервер
# ---------------------------------------------------------------- карточки (создать / изменить / удалить)
CARD_PAGES = ['index.html'] + list(SECTIONS.values())
HREF_RE = re.compile(r"""<h2>\s*<a\b[^>]*?\bhref\s*=\s*(['"])(.*?)\1""", re.S)


def norm_href(h):
    return re.sub(r'^(?:\./|/)+', '', html.unescape(h or '').strip())


def card_href(c):
    m = HREF_RE.search(c)
    return html.unescape(m.group(2)).strip() if m else ''


def fix_href(h):
    h = (h or '').strip()
    if not h:
        raise ValueError('Укажите ссылку.')
    if re.search(r'[\s<>\'"]', h) or re.match(r'(?i)^(?:javascript|data|vbscript):', h):
        raise ValueError('Недопустимая ссылка (пробелы, кавычки и javascript: нельзя).')
    if not re.match(r'^(?:[a-z][a-z0-9+.-]*:|//|\./|\.\./|/|#)', h, re.I):
        h = './' + h
    return h


def card_fields(d):
    title = clean(d, 'title')
    if not title:
        raise ValueError('Заполните название.')
    return title, clean(d, 'en'), clean(d, 'tags'), fix_href(clean(d, 'href'))


def card_pages_existing():
    return [n for n in CARD_PAGES if (ROOT / n).is_file()]


def backup_files(names):
    base = ROOT / '_backup' / datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    b, i = base, 1
    while b.exists():
        i += 1
        b = Path('%s-%d' % (base, i))
    b.mkdir(parents=True)
    for n in names:
        shutil.copy2(str(ROOT / n), str(b / n))
    return b


def list_cards():
    res, pos = [], {}
    for name in card_pages_existing():
        try:
            s = read(ROOT / name)
        except (OSError, UnicodeDecodeError):
            continue
        for m in CARD_RE.finditer(s):
            href = card_href(m.group(0))
            if not href:
                continue
            key = norm_href(href)
            t, en, tags, standard = parse_card(m.group(0))
            if key not in pos:
                pos[key] = len(res)
                res.append({'key': key, 'href': href, 'title': t, 'en': en, 'tags': tags_str(tags),
                            'standard': True, 'pages': []})
            c = res[pos[key]]
            if name not in c['pages']:
                c['pages'].append(name)
            if not standard:
                c['standard'] = False
    return res


def create_card(d):
    title, en, tags_raw, href = card_fields(d)
    tags = norm_tags(tags_raw)
    key = norm_href(href)
    pages = []
    for n in (d.get('pages') if isinstance(d.get('pages'), list) else []):
        if n in CARD_PAGES and n not in pages:
            pages.append(n)
    if not pages:
        raise ValueError('Выберите хотя бы одну страницу.')
    new = {}
    for name in pages:
        p = ROOT / name
        if not p.is_file():
            raise ValueError('Нет файла %s.' % name)
        s = read(p)
        for m in CARD_RE.finditer(s):
            if norm_href(card_href(m.group(0))) == key:
                raise ValueError('Карточка с такой ссылкой уже есть в %s.' % name)
        idx = s.find('<div class="card">')
        if idx == -1:
            raise ValueError('В %s не нашёл ни одной карточки, не знаю, куда вставить.' % name)
        nl = nl_of(s)
        new[name] = s[:idx] + card_html_href(href, title, en, tags, nl) + nl + nl + s[idx:]
    backup = backup_files(list(new))
    for name, text in new.items():
        write(ROOT / name, text)
    return {'ok': True, 'key': key, 'pages': list(new), 'backup': '_backup/' + backup.name}


def save_card(d):
    key = norm_href(clean(d, 'key'))
    title, en, tags_raw, href = card_fields(d)
    o = d.get('orig') if isinstance(d.get('orig'), dict) else {}
    tchg = title != clean(o, 'title')
    echg = en != clean(o, 'en')
    gchg = tags_raw != clean(o, 'tags')
    try:
        hchg = href != fix_href(clean(o, 'href'))
    except ValueError:
        hchg = True
    if not (tchg or echg or gchg or hchg):
        return {'ok': True, 'changed': False, 'notes': []}
    newkey = norm_href(href)
    names = card_pages_existing()
    if hchg and newkey != key:
        for name in names:
            for m in CARD_RE.finditer(read(ROOT / name)):
                if norm_href(card_href(m.group(0))) == newkey:
                    raise ValueError('Карточка с такой ссылкой уже есть в %s.' % name)
    res, notes, found = {}, [], 0
    for name in names:
        s = read(ROOT / name)
        out, last = [], 0
        for m in CARD_RE.finditer(s):
            c = m.group(0)
            if norm_href(card_href(c)) != key:
                continue
            found += 1
            ct, cen, ctags, standard = parse_card(c)
            chref = card_href(c)
            if not standard:
                notes.append('Карточка в %s нестандартная - её не менял.' % name)
                continue
            new = (title if tchg else ct, en if echg else cen,
                   norm_tags(tags_raw) if gchg else ctags, href if hchg else chref)
            if new == (ct, cen, ctags, chref):
                continue
            out.append(s[last:m.start()])
            out.append(card_html_href(new[3], new[0], new[1], new[2], nl_of(s)))
            last = m.end()
        if out:
            out.append(s[last:])
            res[name] = ''.join(out)
    if not found:
        raise ValueError('Карточка не найдена (список мог устареть, обновите страницу).')
    if not res:
        return {'ok': True, 'changed': False, 'notes': notes}
    backup = backup_files(list(res))
    for name, text in res.items():
        write(ROOT / name, text)
    return {'ok': True, 'changed': True, 'key': newkey, 'pages': list(res),
            'backup': '_backup/' + backup.name, 'notes': notes}


def delete_card(d):
    key = norm_href(clean(d, 'key'))
    if not key:
        raise ValueError('Не указана карточка.')
    res, found = {}, 0
    for name in card_pages_existing():
        s = read(ROOT / name)
        out, last = [], 0
        for m in CARD_RE.finditer(s):
            if norm_href(card_href(m.group(0))) != key:
                continue
            found += 1
            gap = re.match(r'(?:[ \t]*\r?\n){0,2}', s[m.end():]).end()
            out.append(s[last:m.start()])
            last = m.end() + gap
        if out:
            out.append(s[last:])
            res[name] = ''.join(out)
    if not found:
        raise ValueError('Карточка не найдена (список мог устареть, обновите страницу).')
    article = None
    if d.get('with_file'):
        mm = re.match(r'^([a-z0-9_-]+)/([^/]+)\.html$', key)
        if mm and mm.group(1) in SECTIONS:
            article = (mm.group(1), article_path(mm.group(1), mm.group(2)))
    backup = backup_files(list(res))
    moved = None
    if article:
        dest = backup / article[0]
        dest.mkdir(exist_ok=True)
        shutil.move(str(article[1]), str(dest / article[1].name))
        moved = '_backup/%s/%s/%s' % (backup.name, article[0], article[1].name)
    for name, text in res.items():
        write(ROOT / name, text)
    return {'ok': True, 'pages': list(res), 'backup': '_backup/' + backup.name, 'moved': moved}


# ---------------------------------------------------------------- git (pull / push, как push.bat)
GIT_LOCK = threading.Lock()


def git(*args, timeout=180):
    """Запускает git в папке сайта, возвращает (код, вывод)."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_EDITOR='true')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        p = subprocess.run(['git', '-c', 'core.quotepath=false'] + list(args), cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                           timeout=timeout, creationflags=flags)
    except FileNotFoundError:
        raise ValueError('git не найден. Установите Git и перезапустите админку.')
    except subprocess.TimeoutExpired:
        raise ValueError('git завис больше %d сек. и был остановлен (возможно, просит логин/пароль).' % timeout)
    return p.returncode, p.stdout.decode('utf-8', 'replace').strip()


def git_action(d):
    action = d.get('action')
    if action not in ('pull', 'push'):
        raise ValueError('Неизвестное действие git.')
    if not GIT_LOCK.acquire(blocking=False):
        raise ValueError('Другая git-операция ещё выполняется.')
    log = []

    def step(title, *args):
        code, out = git(*args)
        log.append('$ git %s\n%s' % (title, out or '(пусто)'))
        return code

    try:
        if action == 'pull':
            ok = step('pull --no-edit', 'pull', '--no-edit') == 0
        else:
            step('status --short', 'status', '--short')
            ok = step('add .', 'add', '.') == 0
            if ok:
                if git('diff', '--cached', '--quiet')[0] == 0:
                    log.append('Нечего коммитить, просто отправляю то, что уже закоммичено.')
                else:
                    msg = datetime.datetime.now().strftime('here %Y-%m-%d %H:%M')
                    ok = step('commit -m "%s"' % msg, 'commit', '-m', msg) == 0
            if ok:
                ok = step('push', 'push') == 0
        if not ok:
            low = '\n'.join(log).lower()
            if 'dubious ownership' in low or 'safe.directory' in low:
                log.append('git не доверяет этой папке. Выполните один раз в терминале:\n'
                           "  git config --global --add safe.directory '*'")
            if any(k in low for k in ('could not read username', 'authentication failed', 'permission denied',
                                      'invalid username', 'terminal prompts disabled', 'error: 403', 'returned error: 403')):
                log.append('Похоже на ошибку авторизации. Выполните в терминале (Termux):\n'
                           '  gh auth status        (у токена должен быть доступ repo)\n'
                           '  gh auth setup-git     (подключает токен gh к git)\n'
                           '  git remote -v         (адрес должен быть https://, не git@)')
        if not ok:
            try:
                log.append('Диагностика:\n  папка: %s\n  remote: %s\n  credential.helper: %s' % (
                    ROOT,
                    git('remote', '-v')[1].replace('\n', '\n          ') or '(нет)',
                    git('config', '--show-origin', '--get-all', 'credential.helper')[1].replace('\n', '\n          ') or '(не настроен)'))
            except ValueError:
                pass
        log.append('Готово.' if ok else 'Ошибка: git вернул ненулевой код.')
        return {'ok': ok, 'log': '\n\n'.join(log)}
    finally:
        GIT_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        if self.headers.get('Host', '') not in ALLOWED_HOSTS:
            return self.send(403, 'forbidden', 'text/plain')
        path = unquote(urlparse(self.path).path)
        if path in ('/', '/admin'):
            return self.send(200, UI, 'text/html; charset=utf-8')
        if path == '/api/tags':
            return self.send_json([{'tag': t, 'count': c} for t, c in known_tags()])
        if path == '/api/articles':
            return self.send_json(list_articles())
        if path == '/api/cards':
            return self.send_json(list_cards())
        target = (ROOT / path.lstrip('/')).resolve()
        visible = ROOT in target.parents and not any(
            p.startswith(('.', '_')) for p in target.relative_to(ROOT).parts)
        if not (visible and target.is_file() and target.suffix != '.py'):
            return self.send(404, 'not found', 'text/plain')
        ctype = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
        if ctype in ('text/html', 'application/javascript', 'text/javascript'):
            ctype += '; charset=utf-8'
        self.send(200, target.read_bytes(), ctype)

    def do_POST(self):
        # заголовок X-Admin нельзя отправить с чужого сайта без разрешения (CORS), это защита от CSRF
        if self.headers.get('Host', '') not in ALLOWED_HOSTS or self.headers.get('X-Admin') != '1':
            return self.send(403, 'forbidden', 'text/plain')
        try:
            size = int(self.headers.get('Content-Length') or 0)
            data = json.loads(self.rfile.read(size).decode('utf-8'))
            route = urlparse(self.path).path
            if route == '/api/preview':
                return self.send_json({'html': preview_html(data)})
            if route == '/api/publish':
                return self.send_json(publish(data))
            if route == '/api/upload':
                return self.send_json(upload(data))
            if route == '/api/load':
                return self.send_json(load_article(data))
            if route == '/api/save':
                return self.send_json(save_article(data))
            if route == '/api/card_create':
                return self.send_json(create_card(data))
            if route == '/api/card_save':
                return self.send_json(save_card(data))
            if route == '/api/card_delete':
                return self.send_json(delete_card(data))
            if route == '/api/git':
                return self.send_json(git_action(data))
            return self.send_json({'ok': False, 'error': 'unknown route'}, 404)
        except ValueError as e:
            return self.send_json({'ok': False, 'error': str(e)})
        except Exception as e:  # noqa
            return self.send_json({'ok': False, 'error': 'Ошибка: %s' % e}, 500)


UI = r"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><title>Админка сайта</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font-family:Arial,sans-serif;margin:0;background:#f1f1f1;color:#222}
header{background:#333;color:#fff;padding:12px 20px;font-size:18px;display:flex;align-items:center;gap:8px}
header .sp{flex:1}
header button{padding:6px 16px;border:0;border-radius:6px;color:#fff;font:inherit;font-size:14px;cursor:pointer}
#gitPull{background:#0065cc}#gitPush{background:#4CAF50}
header button:disabled{background:#777;cursor:wait}
#gitbox{margin:16px 16px 0;padding:12px 16px;border-radius:12px;background:#fff;box-shadow:0 0 8px rgba(0,0,0,.15)}
#gitbox.err{background:#fdecea}#gitbox.ok{background:#e6f4ea}
#gitlog{margin:6px 0 0;white-space:pre-wrap;font:13px/1.4 Consolas,monospace;max-height:260px;overflow:auto}
main{display:grid;grid-template-columns:minmax(340px,500px) 1fr;gap:16px;padding:16px}
@media(max-width:900px){main{grid-template-columns:1fr}}
.box{background:#fff;border-radius:12px;padding:16px;box-shadow:0 0 8px rgba(0,0,0,.15)}
label{display:block;font-size:13px;color:#555;margin:10px 0 3px}
input,select,textarea{width:100%;box-sizing:border-box;padding:8px;border:1px solid #ccc;border-radius:6px;font:inherit}
textarea{min-height:280px;font-family:Consolas,monospace;font-size:14px}
.bar{display:flex;gap:6px;flex-wrap:wrap;margin:6px 0}
.bar button,#coverBtn{padding:5px 10px;border:1px solid #bbb;background:#f7f7f7;border-radius:6px;cursor:pointer}
.chips span{display:inline-block;margin:2px 4px 2px 0;padding:1px 9px;border-radius:12px;background:#eaf2fb;color:#0065cc;font-size:13px;cursor:pointer}
.chips span.on{background:#0065cc;color:#fff}
.pub{margin-top:14px;padding:10px 22px;background:#4CAF50;color:#fff;border:0;border-radius:6px;font-size:16px;cursor:pointer}
.hint{font-size:12px;color:#777;margin-top:4px}
#msg{margin-top:12px;padding:10px;border-radius:6px;display:none;font-size:14px;line-height:1.5}
#msg.ok{display:block;background:#e6f4ea}#msg.err{display:block;background:#fdecea}
.tabs{display:flex;gap:6px;margin-bottom:8px}
.tabs button{flex:1;padding:8px;border:1px solid #bbb;background:#f7f7f7;border-radius:6px;cursor:pointer;font:inherit}
.tabs button.on{background:#333;color:#fff;border-color:#333}
#picker select{margin-top:6px}
#editnote{margin:8px 0;padding:8px 10px;border-radius:6px;background:#fff8e1;font-size:13px;line-height:1.5}
#editnote button{margin-top:6px;padding:4px 10px;border:1px solid #bbb;background:#f7f7f7;border-radius:6px;cursor:pointer}
input:disabled,select:disabled,.bar button:disabled,#coverBtn:disabled{background:#eee;color:#888;cursor:not-allowed}
.cnote{margin:8px 0;padding:8px 10px;border-radius:6px;background:#fff8e1;font-size:13px;line-height:1.5}
#cPages label{display:inline-flex;gap:4px;align-items:center;margin:2px 10px 2px 0;font-size:14px;color:#222}
#cPages input,#cFileBox input{width:auto}
#cFileBox label{display:flex;gap:6px;align-items:center;color:#222}
.gbtn{padding:10px 18px;border:1px solid #bbb;background:#f7f7f7;border-radius:6px;font-size:15px;cursor:pointer}
.gbtn.del{background:#d9534f;color:#fff;border-color:#d9534f}
#cMsg{margin-top:12px;padding:10px;border-radius:6px;display:none;font-size:14px;line-height:1.5}
#cMsg.ok{display:block;background:#e6f4ea}#cMsg.err{display:block;background:#fdecea}
#clist{max-height:75vh;overflow:auto;margin-top:8px}
.crow{padding:8px 10px;border:1px solid #e2e2e2;border-radius:8px;margin-bottom:6px;cursor:pointer}
.crow:hover{background:#f5f9ff}.crow.on{border-color:#0065cc;background:#eaf2fb}
.crow small{display:block;color:#777;word-break:break-all}
.crow .pg{display:inline-block;margin:3px 4px 0 0;padding:0 7px;border-radius:10px;background:#e4e4e4;font-size:11px}
iframe{width:100%;height:80vh;border:1px solid #ddd;border-radius:8px;background:#fff}
</style></head><body>
<header><span>Админка сайта</span><span class="sp"></span><button type="button" id="gitPull" title="git pull">Pull (скачать)</button><button type="button" id="gitPush" title="git add . + commit + push">Push (загрузить)</button></header>
<div id="gitbox" hidden><b id="gitTitle"></b><pre id="gitlog"></pre></div>
<main>
<div class="box">
<div class="tabs"><button type="button" id="tabNew" class="on">Новая статья</button><button type="button" id="tabEdit">Редактировать</button><button type="button" id="tabCards">Карточки</button></div>
<div id="artForm">
<div id="picker" hidden>
<input id="q" placeholder="Поиск по названию или имени файла…">
<select id="art" size="9"></select>
</div>
<div id="editnote" hidden></div>
<label>Название статьи</label><input id="title">
<label>Название на английском (идёт в карточку)</label><input id="en">
<label>Имя файла (латиницей, без .html)</label><input id="slug">
<label>Рубрика</label>
<select id="section"><option value="it">IT</option><option value="live">LIVE</option><option value="other">OTHER</option><option value="game">GAME</option><option value="zen">ZEN</option><option value="soft">SOFT</option><option value="apk">APK</option><option value="w">W</option></select>
<label>Описание для meta</label><input id="desc">
<label>Ключевые слова через запятую</label><input id="keys">
<label>Теги (#a #b), на английском</label><input id="tags" placeholder="#termux #android">
<div class="chips" id="chips"></div>
<label>Картинка-обложка (файл из img/, необязательно)</label>
<div style="display:flex;gap:6px"><input id="image" placeholder="cron.webp"><button type="button" id="coverBtn" style="white-space:nowrap">Обзор…</button></div>
<input type="file" id="coverFile" accept="image/*" hidden>
<label>Текст</label>
<div class="bar">
<button type="button" data-b="\n## |" data-txt="1">Заголовок</button>
<button type="button" data-b="\n'''\n|\n'''\n" data-txt="1">Код</button>
<button type="button" data-b='<a href="https://" target="_blank" rel="noopener noreferrer">|</a>'>Ссылка</button>
<button type="button" data-b="<b>|</b>">Жирный</button>
<button type="button" id="imgBtn">Картинка</button>
<input type="file" id="imgFile" accept="image/*" hidden>
<button type="button" id="fileBtn">Файл</button>
<input type="file" id="fileFile" hidden>
</div>
<textarea id="text" placeholder="Каждая строка = отдельный абзац &lt;p&gt;. Код между строками '''"></textarea>
<div class="hint">Каждая строка = свой &lt;p&gt;. "## " в начале строки = заголовок. Код между строками ''' и '''. «Картинка» и «Файл» копируют файл в папку img/ выбранной рубрики («Файл» ещё и вставляет ссылку для скачивания). HTML-блок (картинка, список) держится до первой пустой строки.</div>
<button class="pub" id="pub" type="button">Опубликовать</button>
<div id="msg"></div>
</div>
<div id="cardsView" hidden>
<div class="cnote" id="cnote"></div>
<label>Название</label><input id="cTitle">
<label>Название на английском</label><input id="cEn">
<label>Теги (#a #b)</label><input id="cTags" placeholder="#termux #android">
<label>Ссылка</label><input id="cHref" placeholder="./it/my-article.html или https://...">
<div id="cPagesBox"><label>Добавить на страницы</label><div id="cPages"></div></div>
<div id="cFileBox" hidden><label><input type="checkbox" id="cDelFile"> при удалении перенести файл статьи в _backup</label></div>
<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:14px">
<button class="pub" id="cSave" type="button" style="margin-top:0">Создать карточку</button>
<button type="button" id="cNew" class="gbtn">Новая</button>
<button type="button" id="cDel" class="gbtn del" hidden>Удалить</button>
</div>
<div id="cMsg"></div>
</div>
</div>
<div class="box" id="pvBox"><b>Предпросмотр</b><iframe id="pv"></iframe></div>
<div class="box" id="cardsList" hidden><b>Карточки на сайте</b> <span class="hint" id="ccount"></span>
<input id="cq" placeholder="Поиск по названию, ссылке, тегам..." style="margin-top:8px"><div id="clist"></div></div>
</main>
<script>
const $=id=>document.getElementById(id);
const F=['title','en','slug','section','desc','keys','tags','image','text'];
let slugTouched=false, timer, scrollY=0, editing=null, dirty=false;
function collect(){const d={};F.forEach(k=>d[k]=$(k).value);d.mode=editing?editing.mode:'new';return d}
async function post(url,data){
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-Admin':'1'},body:JSON.stringify(data)});
  return r.json();
}
async function preview(){
  const r=await post('/api/preview',collect());
  const f=$('pv');try{scrollY=f.contentWindow.scrollY}catch(e){}
  f.onload=()=>{try{f.contentWindow.scrollTo(0,scrollY)}catch(e){}};
  f.srcdoc=r.html!==undefined?r.html:'<pre style="padding:12px;color:#b00;white-space:pre-wrap">'+String(r.error||'').replace(/&/g,'&amp;').replace(/</g,'&lt;')+'</pre>';
}
function schedule(){dirty=true;clearTimeout(timer);timer=setTimeout(preview,500)}
function slugify(s){return s.toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'')}
F.forEach(k=>$(k).addEventListener('input',schedule));
$('slug').addEventListener('input',()=>slugTouched=true);
$('en').addEventListener('input',()=>{if(!slugTouched)$('slug').value=slugify($('en').value)});
document.querySelectorAll('.bar button[data-b]').forEach(b=>b.onclick=()=>{
  const t=$('text'),parts=b.dataset.b.replace(/\\n/g,'\n').split('|');
  const s=t.selectionStart,e=t.selectionEnd;
  t.setRangeText(parts[0]+t.value.slice(s,e)+parts[1],s,e,'end');t.focus();schedule();
});
function currentTags(){return ($('tags').value.match(/#[^\s#]+/g)||[]).map(x=>x.slice(1).toLowerCase())}
function paintChips(){const cur=currentTags();document.querySelectorAll('#chips span').forEach(c=>c.classList.toggle('on',cur.includes(c.dataset.t)))}
async function loadTags(){
  const list=await (await fetch('/api/tags')).json();
  list.slice(0,50).forEach(x=>{
    const s=document.createElement('span');s.textContent='#'+x.tag;s.dataset.t=x.tag;
    s.onclick=()=>{let cur=currentTags();cur=cur.includes(x.tag)?cur.filter(t=>t!==x.tag):cur.concat(x.tag);
      $('tags').value=cur.map(t=>'#'+t).join(' ');paintChips();};
    $('chips').appendChild(s);
  });
}
$('tags').addEventListener('input',paintChips);
$('pub').onclick=async()=>{
  if(editing)return saveEdit();
  const m=$('msg'),r=await post('/api/publish',collect());
  m.className=r.ok?'ok':'err';m.textContent='';
  if(!r.ok){m.textContent=r.error;return}
  m.append('Создано: '+r.page+'. Карточка добавлена в '+r.lists.join(' и ')+'. Копии списков: '+r.backup+'. ');
  const a=document.createElement('a');a.href=r.url;a.target='_blank';a.textContent='Открыть страницу';m.append(a);
  if(r.new_tags.length)m.append(document.createElement('br'),'Новые теги (проверьте опечатки): '+r.new_tags.map(t=>'#'+t).join(' '));
  if(r.bad_tags.length)m.append(document.createElement('br'),'Не латиницей: '+r.bad_tags.map(t=>'#'+t).join(' '));
  m.append(document.createElement('br'),'Осталось залить изменения на GitHub.');
  loadTagsAgain();
};
function loadTagsAgain(){$('chips').textContent='';loadTags().then(paintChips)}

// отправка файла на сервер (section пустой -> общая папка img/)
function fileToDataUrl(file){
  return new Promise((res,rej)=>{const r=new FileReader();r.onload=()=>res(r.result);r.onerror=rej;r.readAsDataURL(file)});
}
async function uploadFile(file,section,files){
  return post('/api/upload',{name:file.name,section:section,files:!!files,data:await fileToDataUrl(file)});
}
// картинка в статью: файл копируется в <рубрика>/img/, в текст вставляется блок со ссылкой
$('imgBtn').onclick=()=>$('imgFile').click();
$('imgFile').onchange=async e=>{
  const f=e.target.files[0];e.target.value='';if(!f)return;
  try{
    const r=await uploadFile(f,$('section').value);
    if(!r.ok){alert(r.error);return}
    const block='\n\n<br>\n<div class="text_image">\n    <center>\n    <img src="img/'+r.name+'" alt="">\n    </center>\n</div>\n<br>\n\n';
    const t=$('text'),s=t.selectionStart,en=t.selectionEnd;
    t.setRangeText(block,s,en,'end');t.focus();schedule();
  }catch(err){alert(err.message)}
};
// любой файл (pdf, zip, apk, mp3...): копируется в <рубрика>/img/, в текст вставляется ссылка для скачивания
$('fileBtn').onclick=()=>$('fileFile').click();
$('fileFile').onchange=async e=>{
  const f=e.target.files[0];e.target.value='';if(!f)return;
  if(f.size>50*1024*1024){alert('Файл больше 50 МБ.');return}
  try{
    const r=await uploadFile(f,$('section').value,true);
    if(!r.ok){alert(r.error);return}
    const isImg=/\.(webp|png|jpe?g|gif|svg)$/i.test(r.name);
    const label=f.name.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
    const block=isImg
      ?'\n\n<br>\n<div class="text_image">\n    <center>\n    <img src="img/'+r.name+'" alt="">\n    </center>\n</div>\n<br>\n\n'
      :'\n\nСкачать: <a href="img/'+r.name+'" download>'+label+'</a>\n\n';
    const t=$('text'),s=t.selectionStart,en=t.selectionEnd;
    t.setRangeText(block,s,en,'end');t.focus();schedule();
  }catch(err){alert(err.message)}
};
// обложка: файл копируется в общую папку img/, имя подставляется в поле
$('coverBtn').onclick=()=>$('coverFile').click();
$('coverFile').onchange=async e=>{
  const f=e.target.files[0];e.target.value='';if(!f)return;
  try{
    const r=await uploadFile(f,'');
    if(!r.ok){alert(r.error);return}
    $('image').value=r.name;schedule();
  }catch(err){alert(err.message)}
};
// ---------- редактирование существующих статей
let articles=[];
const LOCK=['title','en','desc','keys','tags','image','coverBtn'];
function setTab(mode){
  const cards=mode==='cards',edit=mode===true;
  $('tabNew').classList.toggle('on',mode===false);$('tabEdit').classList.toggle('on',edit);
  $('tabCards').classList.toggle('on',cards);
  $('picker').hidden=!edit;
  $('artForm').hidden=cards;$('cardsView').hidden=!cards;
  $('pvBox').hidden=cards;$('cardsList').hidden=!cards;
}
function applyMode(){
  const m=editing?editing.mode:'new';
  $('slug').disabled=$('section').disabled=!!editing;
  LOCK.forEach(id=>$(id).disabled=(m==='file'));
  document.querySelectorAll('.bar button[data-txt]').forEach(b=>b.disabled=(m==='html'||m==='file'));
  $('pub').textContent=editing?'Сохранить изменения':'Опубликовать';
  const n=$('editnote');n.textContent='';
  if(!editing){n.hidden=true;return}
  n.hidden=false;
  n.append({
    text:'Редактирование: '+editing.section+'/'+editing.slug+'.html. Имя файла и рубрику менять нельзя.',
    html:'Статья написана не по шаблону админки, поэтому тело открыто как сырой HTML и сохранится без преобразований (кнопки «Заголовок» и «Код» отключены).',
    file:'Открыт весь файл целиком. Поля выше не используются, правьте HTML ниже. Карточки в списках в этом режиме не меняются.'
  }[m]);
  if(m!=='file'&&!editing.card)n.append(document.createElement('br'),'Карточка статьи в списках не найдена: название на английском и теги сохранены не будут.');
  if(m!=='file'){
    n.append(document.createElement('br'));
    const b=document.createElement('button');b.type='button';b.textContent='Весь файл';
    b.onclick=()=>openArticle(editing.section,editing.slug,'file');n.append(b);
  }
}
function resetForm(){
  F.forEach(k=>{if(k!=='section')$(k).value=''});
  editing=null;slugTouched=false;dirty=false;
  $('msg').className='';$('msg').textContent='';
  applyMode();paintChips();
}
async function loadArticles(){
  articles=await (await fetch('/api/articles')).json();renderList();
}
function renderList(){
  const q=$('q').value.trim().toLowerCase(),sel=$('art'),groups={};
  sel.textContent='';
  articles.forEach(a=>{
    if(q&&!(a.title.toLowerCase().includes(q)||a.slug.toLowerCase().includes(q)))return;
    (groups[a.section]=groups[a.section]||[]).push(a);
  });
  [...$('section').options].map(o=>o.value).forEach(sec=>{
    if(!groups[sec])return;
    const g=document.createElement('optgroup');g.label=sec.toUpperCase();
    groups[sec].forEach(a=>{
      const o=document.createElement('option');o.value=sec+'/'+a.slug;o.textContent=a.title+'  ('+a.slug+')';
      if(editing&&editing.section===sec&&editing.slug===a.slug)o.selected=true;
      g.appendChild(o);
    });
    sel.appendChild(g);
  });
}
async function openArticle(section,slug,force){
  if(dirty&&!confirm('Есть несохранённые правки. Открыть без сохранения?')){renderList();return}
  const r=await post('/api/load',{section:section,slug:slug,force:force||''});
  if(!r.ok){alert(r.error);renderList();return}
  F.forEach(k=>{if(r[k]!==undefined)$(k).value=r[k]});
  editing={section:r.section,slug:r.slug,mode:r.mode,card:r.card};
  slugTouched=true;dirty=false;
  $('msg').className='';$('msg').textContent='';
  applyMode();paintChips();renderList();preview();
}
async function saveEdit(){
  const m=$('msg'),r=await post('/api/save',collect());
  m.className=r.ok?'ok':'err';m.textContent='';
  if(!r.ok){m.textContent=r.error;return}
  if(!r.changed){m.textContent='Изменений нет, файлы не тронуты.';return}
  m.append('Сохранено: '+r.page+'. ');
  if(r.lists.length)m.append('Карточка обновлена в '+r.lists.join(' и ')+'. ');
  m.append('Копии до правки: '+r.backup+'. ');
  const a=document.createElement('a');a.href=r.url;a.target='_blank';a.textContent='Открыть страницу';m.append(a);
  (r.notes||[]).forEach(t=>m.append(document.createElement('br'),t));
  m.append(document.createElement('br'),'Осталось залить изменения на GitHub.');
  dirty=false;loadArticles();loadTagsAgain();
}
$('tabEdit').onclick=async()=>{setTab(true);if(!articles.length)await loadArticles();$('q').focus()};
$('tabNew').onclick=()=>{
  if(editing){
    if(dirty&&!confirm('Есть несохранённые правки. Начать новую статью без сохранения?'))return;
    resetForm();preview();
  }
  setTab(false);
};
$('q').addEventListener('input',renderList);
$('art').onchange=()=>{const v=$('art').value;if(!v)return;const i=v.indexOf('/');openArticle(v.slice(0,i),v.slice(i+1))};
// ---------- карточки
let cards=[],cardEd=null,cardOrig=null;
function buildPages(){
  const box=$('cPages');box.textContent='';
  [['index.html','Главная']].concat([...$('section').options].map(o=>[o.value+'.html',o.textContent])).forEach(p=>{
    const l=document.createElement('label'),c=document.createElement('input');
    c.type='checkbox';c.value=p[0];c.checked=(p[0]==='index.html');
    l.append(c,p[1]);box.appendChild(l);
  });
}
function cardForm(c){
  cardEd=c;
  $('cTitle').value=c?c.title:'';$('cEn').value=c?c.en:'';$('cTags').value=c?c.tags:'';$('cHref').value=c?c.href:'';
  cardOrig=c?{title:c.title,en:c.en,tags:c.tags,href:c.href}:null;
  $('cPagesBox').hidden=!!c;$('cDel').hidden=!c;
  $('cSave').textContent=c?'Сохранить карточку':'Создать карточку';
  const n=$('cnote');
  n.textContent=c?('Редактирование: '+c.key+'. Изменения применятся на всех страницах, где есть карточка ('+c.pages.join(', ')+'). Файл статьи не переименовывается.')
    :'Новая карточка. Для статьи укажите ссылку вида ./it/имя.html, можно и внешний адрес https://...';
  if(c&&!c.standard)n.append(document.createElement('br'),'Нестандартная разметка: такие карточки админка не меняет, только удаляет.');
  $('cFileBox').hidden=!(c&&/^[a-z0-9_-]+\/[^\/]+\.html$/.test(c.key));$('cDelFile').checked=false;
  renderCards();
}
async function loadCards(){cards=await (await fetch('/api/cards')).json();renderCards()}
function renderCards(){
  const q=$('cq').value.trim().toLowerCase(),box=$('clist');box.textContent='';
  const list=cards.filter(c=>!q||(c.title+' '+c.key+' '+c.en+' '+c.tags).toLowerCase().includes(q));
  $('ccount').textContent='Всего: '+cards.length+(q?', найдено: '+list.length:'');
  list.forEach(c=>{
    const d=document.createElement('div');d.className='crow'+(cardEd&&cardEd.key===c.key?' on':'');
    const b=document.createElement('b'),s=document.createElement('small');
    b.textContent=c.title||'(без названия)';s.textContent=c.key+(c.tags?'  '+c.tags:'');
    d.append(b,s);
    c.pages.forEach(p=>{const g=document.createElement('span');g.className='pg';g.textContent=p.replace('.html','');d.appendChild(g)});
    d.onclick=()=>{cardForm(c);$('cMsg').className='';$('cMsg').textContent=''};
    box.appendChild(d);
  });
}
$('cq').addEventListener('input',renderCards);
$('tabCards').onclick=async()=>{setTab('cards');await loadCards()};
$('cNew').onclick=()=>{cardForm(null);$('cMsg').className='';$('cMsg').textContent='';$('cTitle').focus()};
$('cSave').onclick=async()=>{
  const m=$('cMsg'),d={title:$('cTitle').value,en:$('cEn').value,tags:$('cTags').value,href:$('cHref').value};
  let r;
  if(cardEd){d.key=cardEd.key;d.orig=cardOrig;r=await post('/api/card_save',d)}
  else{d.pages=[...document.querySelectorAll('#cPages input:checked')].map(x=>x.value);r=await post('/api/card_create',d)}
  m.className=r.ok?'ok':'err';m.textContent='';
  if(!r.ok){m.textContent=r.error;return}
  if(cardEd&&!r.changed){
    m.textContent='Изменений нет, файлы не тронуты.';
    (r.notes||[]).forEach(t=>m.append(document.createElement('br'),t));return;
  }
  m.append((cardEd?'Сохранено в: ':'Создано в: ')+r.pages.join(', ')+'. Копии: '+r.backup+'.');
  (r.notes||[]).forEach(t=>m.append(document.createElement('br'),t));
  m.append(document.createElement('br'),'Осталось залить изменения на GitHub.');
  await loadCards();
  const c=cards.find(x=>x.key===r.key);if(c)cardForm(c);
};
$('cDel').onclick=async()=>{
  if(!cardEd||!confirm('Удалить карточку «'+cardEd.title+'» со страниц: '+cardEd.pages.join(', ')+'?'))return;
  const m=$('cMsg'),r=await post('/api/card_delete',{key:cardEd.key,with_file:$('cDelFile').checked&&!$('cFileBox').hidden});
  m.className=r.ok?'ok':'err';m.textContent='';
  if(!r.ok){m.textContent=r.error;return}
  m.append('Удалено из: '+r.pages.join(', ')+'. Копии: '+r.backup+'.');
  if(r.moved)m.append(document.createElement('br'),'Файл статьи перенесён в '+r.moved+'.');
  m.append(document.createElement('br'),'Осталось залить изменения на GitHub.');
  cardForm(null);await loadCards();
};
buildPages();cardForm(null);
// ---------- git: pull / push
async function runGit(action){
  const btns=[$('gitPull'),$('gitPush')],box=$('gitbox');
  if(action==='pull'&&dirty&&!confirm('Есть несохранённые правки в форме. Всё равно сделать pull?'))return;
  btns.forEach(b=>b.disabled=true);
  box.hidden=false;box.className='';
  $('gitTitle').textContent=action==='pull'?'git pull…':'git add + commit + push…';
  $('gitlog').textContent='Выполняется…';
  try{
    const r=await post('/api/git',{action:action});
    box.className=r.ok?'ok':'err';
    $('gitTitle').textContent=(action==='pull'?'Pull: ':'Push: ')+(r.ok?'успешно':'ошибка');
    $('gitlog').textContent=r.log||r.error||'';
    if(r.ok&&action==='pull'){if(articles.length)loadArticles();loadTagsAgain()}
  }catch(e){
    box.className='err';$('gitTitle').textContent='Ошибка';$('gitlog').textContent=String(e);
  }
  btns.forEach(b=>b.disabled=false);
}
$('gitPull').onclick=()=>runGit('pull');
$('gitPush').onclick=()=>runGit('push');
loadTags();preview();
</script></body></html>
"""


def main():
    server = None
    for port in range(8000, 8011):
        try:
            server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
            break
        except OSError:
            continue
    if server is None:
        print('Не нашёл свободный порт 8000-8010.')
        return
    ALLOWED_HOSTS.update(['127.0.0.1:%d' % port, 'localhost:%d' % port])
    if not (ROOT / 'index.html').exists():
        print('Внимание: рядом с admin.py нет index.html, положите admin.py в папку сайта.')
    url = 'http://localhost:%d/' % port
    print('Админка: %s   (остановить: Ctrl+C)' % url)
    try:
        webbrowser.open(url)
    except Exception:  # noqa
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nОстановлено.')


if __name__ == '__main__':
    main()