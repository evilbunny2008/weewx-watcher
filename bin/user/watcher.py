"""watcher: says when WeeWX or an installed extension has a newer version or keeps failing.

Checks once a week in the background, writes the result to the log and, if set
up, sends a message the first time a new version is seen, with a command to copy:
by Telegram, email, ntfy, Discord or a webhook. It never installs or changes anything itself. If switched on, it also
sends the errors WeeWX and its extensions log, and says when a sensor goes quiet.

    python3 watcher.py                    check now and print the result
    python3 watcher.py --setup ntfy       set up messages: telegram, email, ntfy, discord or webhook
    python3 watcher.py --setup github     use a GitHub token, for more requests an hour
    python3 watcher.py --test             send a test message by each that is set up

Copyright (C) 2026 Thoreman. GPLv3, see LICENSE.
"""
import argparse
import ast
import atexit
import collections
import contextlib
import email.message
import email.utils
import getpass
import hashlib
import html
import io
import json
import logging
import os
import re
import shlex
import smtplib
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import warnings
import zipfile

VERSION = '0.5.1'
log = logging.getLogger(__name__)

# Installer name (lower case) -> (where it is published, what holds its true version:
# a module, a skin's skin.conf or None). An extension can say where it is published
# itself, with UPDATE_SOURCE = 'github:owner/repository' in its install.py, and
# [Watcher] [[extensions]] overrides both.
KNOWN = {
    'aero': ('github:sankara/weewx-skin-aero', None),
    'aganetwx': ('github:aganet/weewx-aganetwx', None),
    'aggregatedvalues': ('github:evilbunny2008/AggregatedValues', None),
    'airlink': ('github:chaunceygardiner/weewx-airlink', None),
    'airq': ('github:roe-dl/weewx-airQ', None),
    'ambientweatherapi': ('github:themoosman/weewx-ambientweatherapi-json', None),
    'aprs-formatter': ('github:cavedon/weewx-aprs', None),
    'aqi': ('github:jonathankoren/weewx-aqi', None),
    'archivelistener': ('github:evilbunny2008/ArchiveListener', None),
    'as3935': ('github:matthewwall/weewx-as3935', None),
    'belchertown': ('github:poblabs/weewx-belchertown', None),
    'bootstrap': ('github:brewster76/fuzzy-archer', None),
    'byows_rpi': ('github:jardiamj/BYOWS_RPi', None),
    'celestial': ('github:chaunceygardiner/weewx-celestial', None),
    'cmon': ('github:matthewwall/weewx-cmon', None),
    'crt': ('github:matthewwall/weewx-crt', None),
    'cwxn': ('github:weewx-packages/weewx-cwxn', None),
    'davishealthapi': ('github:uajqq/weewx-davishealthapi', None),
    'ecowitt_console_emulator': ('github:Millardiang/weewx-ecowitt_console_emulator', None),
    'ecowitt_http': ('github:weewx-contrib/weewx-ecowitt_local_http', None),
    'ecowittcustom': ('zip:https://github.com/WernerKr/Ecowitt-or-DAVIS-stations-and-Season-skin'
                      '/raw/HEAD/ecowittcustom.zip', 'ecowittcustom'),
    'envoy': ('github:matthewwall/weewx-envoy', None),
    'foobot': ('github:matthewwall/weewx-foobot', None),
    'forecast': ('github:matthewwall/weewx-forecast', None),
    'gopher': ('github:boosterl/weewx-gopher', None),
    'gtown': (None, 'skins/gtown/skin.conf'),
    'gtown-api': (None, 'gtown_api'),
    'gts': ('github:roe-dl/weewx-GTS', None),
    'gw1000': ('github:bidord/weewx-gw1000', None),
    'healthchecks': ('github:uajqq/weewx-healthchecks', None),
    'hp3000': ('github:matthewwall/weewx-hp3000', None),
    'hubitat': ('github:dennypage/weewx-hubitat', None),
    'idokep': ('github:lorantkurthy/weewx-idokep', None),
    'influx': ('github:matthewwall/weewx-influx', 'influx'),
    'inigo': ('github:evilbunny2008/weewx-inigo', None),
    'interceptor': ('github:matthewwall/weewx-interceptor', 'interceptor'),
    'jas': ('github:weewx-extensions/jas', None),
    'klimalogg': ('github:matthewwall/weewx-klimalogg', None),
    'loopdata': ('github:chaunceygardiner/weewx-loopdata', None),
    'mesowx': ('github:glennmckechnie/weewx-mesowx', None),
    'meteostick': ('github:matthewwall/weewx-meteostick', None),
    'meteotemplate': ('github:matthewwall/weewx-meteotemplate', None),
    'mqtt': ('github:matthewwall/weewx-mqtt', 'mqtt'),
    'mqttpublish': ('github:weewx-mqtt/publish', None),
    'mqttpublishv2': ('github:evilbunny2008/MQTTPublishV2', None),
    'mqttsubscribe': ('github:weewx-mqtt/subscribe', None),
    'neowx-material': ('github:seehase/neowx-material', None),
    'netatmo': ('github:matthewwall/weewx-netatmo', None),
    'new-belchertown': ('github:uajqq/weewx-belchertown-new', None),
    'nws': ('github:chaunceygardiner/weewx-nws', None),
    'obwx': ('github:stormchasertech/obwx', None),
    'opensensemap': ('github:sbsrouteur/weewx-opensensemap', None),
    'owfs': ('github:matthewwall/weewx-owfs', None),
    'owm': ('github:matthewwall/weewx-owm', 'owm'),
    'photovoltaics': ('github:roe-dl/weewx-photovoltaics', None),
    'postgresql': ('github:tkeffer/weewx-postgresql', None),
    'purple': ('github:chaunceygardiner/weewx-purple', None),
    'purpleair': ('github:bakerkj/weewx-purpleair', None),
    'regionalwetter-sachsen-anhalt': ('github:roe-dl/weewx-rwsa', None),
    'rmi': ('github:boosterl/weewx-rmi', None),
    'rtcr': (None, 'rtcr'),
    'rtldavis': ('github:lheijst/weewx-rtldavis', None),
    's3upload': ('github:wmadill/weewx-S3upload', None),
    'sdr': ('github:matthewwall/weewx-sdr', 'sdr'),
    'sds011': ('github:matthewwall/weewx-sds011', None),
    'setprocessname': ('github:knight-of-ni/WeeWX-SetProcessName', None),
    'sftp': ('github:matthewwall/weewx-sftp', None),
    'sincelastarchiveaccumulator': ('github:evilbunny2008/SinceLastArchiveAccumulator', None),
    'skyfield almanac': ('github:roe-dl/weewx-skyfield-almanac', 'skyfieldalmanac'),
    'sqlbackup': ('github:glennmckechnie/weewx-sqlbackup', None),
    'svg2png': ('github:roe-dl/weewx-svg2png', None),
    'twitter': ('github:matthewwall/weewx-twitter', None),
    'uradmon': ('github:glennmckechnie/weewx-uradmon', None),
    'uwn': ('github:franzenhof/universal-weather-node/tools/weewx', None),
    'vantagenext': ('github:chaunceygardiner/weewx-vantagenext', None),
    'vedirect': ('github:matthewwall/weewx-vedirect', None),
    'wcloud': ('github:matthewwall/weewx-wcloud', None),
    'weatherflowudp': ('github:captain-coredump/weatherflow-udp', None),
    'weatherlinkliveudp': ('github:grebleem/weewx-weatherlinkliveudp', None),
    'weatherprism': ('github:neoground/weatherprism', None),
    'weewx-brultech': ('github:tkeffer/weewx-brultech', None),
    'weewx-ecowittgateway': ('github:Millardiang/weewx-ecowittGateway', None),
    'weewx-live': ('github:Jterrettaz/WeewxLive', None),
    'weewx-wdc': ('github:Daveiano/weewx-wdc', None),
    'wh23xx': ('github:matthewwall/weewx-wh23xx', None),
    'windguru': ('github:claudobahn/weewx-windguru', 'windguru'),
    'windy': ('github:matthewwall/weewx-windy', 'windy'),
    'wlip-emulator': ('github:iiseppi/wlip-emulator', None),
    'wmr200': ('github:weewx/weewx-wmr200', None),
    'wmr89': ('github:tkeffer/weewx-wmr89', None),
    'wns': ('github:roe-dl/weewx-wns', None),
    'ws6in1': ('github:BobAtchley/weewx-ws6in1', None),
    'wxgraphic': ('github:glennmckechnie/weewx-wxgraphic', None),
    'wxobs': ('github:glennmckechnie/weewx-wxobs', None),
    'wxskyfield': ('github:chaunceygardiner/weewx-skyfield', None),
    'wxt5x0': ('github:matthewwall/weewx-wxt5x0', None),
    'wxtoot': ('github:glennmckechnie/weewx-mastodon', None),
    'xaggs': ('github:tkeffer/weewx-xaggs', None),
    'xtide': ('github:chaunceygardiner/weewx-xtide', None),
}
WEEWX = 'github:weewx/weewx'

UPDATE, CURRENT, UNKNOWN = 'update', 'current', 'unknown'
DAY = 86400
MAX_BYTES = 20_000_000
MAX_SOURCE = 1_000_000    # a larger installer or module is not read: it is somebody else's text
REMIND = 30 * DAY         # once, when an update has been left
BROKEN = 21 * DAY         # no answer for this long is worth a message
GAP = 900                 # at least this long between messages about errors

# What a station measures, by WeeWX's names. Not what is worked out from it, which
# would say the same thing twice, nor wind direction, which is empty when it is calm.
MEASURED = re.compile(
    r'(out|in)(Temp|Humidity)|extra(Temp|Humid)\d+|(soil|leaf)Temp\d+|soilMoist\d+|leafWet\d+|windSpeed|rain|barometer'
    r'|radiation|UV|luminosity|illuminance|snowDepth|pm(1_0|2_5|10_0)|co2?|no2|nh3|o3|so2|lightning_(strike_count|Batt)')


# ---- versions ---------------------------------------------------------------

def parse(text):
    """'weewx-belchertown-3.2.3' -> ((3, 2, 3), stable, which test version), or None."""
    m = re.search(r'(?<![\d.])(\d+(?:\.\d+)*)(?:[-_.]?(alpha|beta|dev|pre|rc|a|b)[-_.]?(\d*))?', str(text or ''), re.I)
    if not m or len(m[0]) > 30:
        return None
    parts = [int(n) for p in m[1].split('.') for n in re.findall(r'^0(?=\d)|\d+', p)]     # 2.02 is before 2.1
    while len(parts) > 1 and parts[-1] == 0:        # 2.0 is 2
        parts.pop()
    kind = (m[2] or '').lower()
    return tuple(parts), not kind, ({'dev': 0, 'a': 1, 'b': 2}.get(kind[:3] if kind == 'dev' else kind[:1], 3), int(m[3] or 0)) if kind else ()


def plain(text):
    """The version alone, as its author writes it."""
    m = re.search(r'(?<![\d.])\d+(?:\.\d+)*(?:[-_.]?(?:a|b|rc|alpha|beta|dev|pre)[-_.]?\d*[a-z]?(?![a-z]))?', str(text or ''), re.I)
    return m[0] if m and len(m[0]) <= 30 else None


def newest(versions):
    """The highest stable one, as given, or None."""
    stable = [v for v in versions if parse(v) and parse(v)[1]]
    return max(stable, key=lambda v: parse(v)[0]) if stable else None


def is_newer(latest, installed):
    a, b = parse(latest), parse(installed)
    # a final release follows its own test versions
    return (a[0], a[1], a[2]) > (b[0], b[1], b[2])


# ---- reading files, never running them --------------------------------------

def _text(node, names):
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float)):
        return str(node.value)
    return names.get(node.id) if isinstance(node, ast.Name) else None


def read_source(text):
    """(name, version, every string, description) of an install.py or a module."""
    if len(text) > MAX_SOURCE:
        return None, None, [], None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')     # other people's code
            tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None, None, [], None
    names, name, version, about = {}, None, None, None
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            v = _text(n.value, names)
            if v is not None:
                names.setdefault(n.targets[0].id, v)
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            for k in n.keywords:
                if k.arg == 'version':
                    version = version or _text(k.value, names)
                elif k.arg == 'name':
                    name = name or _text(k.value, names)
                elif k.arg == 'description':
                    about = about or _text(k.value, names)
    for n in ast.walk(tree) if not (name and version) else ():
        if isinstance(n, ast.Dict):             # some give them as a dictionary
            d = {k.value: _text(v, names) for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant)}
            if d.get('name') and d.get('version'):
                name, version, about = name or d['name'], version or d['version'], about or d.get('description')
                break
    if not version:
        found = [v for k, v in names.items() if re.search(r'(^|_)version_*$', k, re.I)
                 and not re.search('required|min|python|weewx', k, re.I) and parse(v)]
        version = found[0] if found else None
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return name, version, strings, about


def _read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    except OSError:
        return None


def short(text):
    """The first sentence of a description, for a phone."""
    t = ' '.join(str(text or '').split())
    t = re.split(r'(?<=[.!]) ', t)[0].rstrip('.')
    return t if len(t) <= 100 else t[:99].rsplit(' ', 1)[0] + '…'


def true_version(user_dir, where):
    if where.endswith('.conf'):
        text = _read(os.path.join(os.path.dirname(os.path.dirname(user_dir)), *where.split('/')))
        m = re.search(r'(?mi)^\s*\w*version\s*=\s*["\']?([\w.]+)', text or '')
        return m and m[1]
    return read_source(_read(os.path.join(user_dir, where + '.py')) or '')[1]


def _on(value, default=True):
    return default if value is None else str(value).strip().lower() in ('true', 'yes', 'on', '1')


def _list(value):
    items = value if isinstance(value, (list, tuple)) else str(value or '').split(',')
    return [str(i).strip() for i in items if str(i).strip()]


def in_use(config, modules, skins):
    """False only when everything the extension brought is known to be unused."""
    if not modules and not skins:
        return True
    services = [s for v in ((config.get('Engine') or {}).get('Services') or {}).values() for s in _list(v)]
    driver = (config.get(str((config.get('Station') or {}).get('station_type'))) or {})
    driver = driver.get('driver') if hasattr(driver, 'get') else None
    if any(s.startswith('user.%s.' % m) or s == 'user.' + m for m in modules for s in services + [str(driver)]):
        return True
    return any(str(r.get('skin')) in skins and _on(r.get('enable'))
               for r in (config.get('StdReport') or {}).values() if hasattr(r, 'get') and r.get('skin'))


def installed(user_dir, config):
    """[{name, version, source, used}] for each extension found."""
    extra = {k.lower(): str(v) for k, v in ((config.get('Watcher') or {}).get('extensions') or {}).items()}
    notes = {k.lower(): ', '.join(_list(v)) for k, v in ((config.get('Watcher') or {}).get('notes') or {}).items()}
    ignore = {n.lower() for n in _list((config.get('Watcher') or {}).get('ignore'))}
    out, seen, claimed, base = [], set(), {'__init__', 'extensions', 'watcher'}, os.path.join(user_dir, 'installer')

    listed = set()

    def add(name, version, modules, skins, own=None, link=None, about=None):
        key = name.lower()
        seen.add(key)
        source, module = KNOWN.get(key, (None, None))
        if module:
            version = true_version(user_dir, module) or version
            if not module.endswith('.conf'):
                modules = modules | {module}
        claimed.update(modules)
        source = extra.get(key) or own or source or link
        if key not in ignore and (source or key != 'watcher'):      # Watcher itself, once it is published
            out.append({'name': name, 'version': plain(version), 'source': source,
                        'used': in_use(config, modules, skins), 'note': notes.get(key), 'true': bool(module),
                        'about': short(about), 'by_hand': key not in listed})

    for folder in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        text = _read(os.path.join(base, folder, 'install.py'))
        if text is None:
            continue
        name, version, strings, about = read_source(text)
        listed.add((name or folder).lower())
        every = '\n'.join(strings)
        own = re.search(r'(?m)^\s*UPDATE_SOURCE\s*=\s*["\']((?:github|zip):[^"\']+)', text)
        links = {m for m in re.findall(r'github\.com/([\w.-]+/[\w.-]+)', text) if not m.lower().startswith('weewx/')}
        links = {re.sub(r'\.git$', '', m).lower(): re.sub(r'\.git$', '', m) for m in links}
        add(name or folder, version, set(re.findall(r'\bbin/user/(\w+)\.py', every)),
            set(re.findall(r'\bskins/([\w.-]+)/', every)),
            own and own[1], 'github:' + next(iter(links.values())) if len(links) == 1 else None, about)
    # copied in by hand, so WeeWX does not list them
    for key, (_, module) in KNOWN.items():
        if module and not module.endswith('.conf') and key not in seen and os.path.exists(os.path.join(user_dir, module + '.py')):
            add(key, None, set(), set())
    # and those nothing is known about: an extension's own helpers share its name
    stems = tuple(re.sub(r'\W+', '_', n) for n in seen)
    loose = sorted(f[:-3] for f in os.listdir(user_dir) if f.endswith('.py') and f[:-3] not in claimed
                   and not f.lower().startswith(stems)) if os.path.isdir(user_dir) else []
    for name in loose:
        if not {name.lower(), name.lower() + '.py'} & ignore:      # it is shown with .py, so take either
            out.append({'name': name + '.py', 'version': None, 'source': extra.get(name.lower()), 'loose': True, 'by_hand': True, 'about': None,
                        'used': in_use(config, {name}, set()), 'note': notes.get(name.lower())})
            if out[-1]['source']:
                out[-1]['version'] = plain(true_version(user_dir, name))
    return out


# ---- what is published ------------------------------------------------------

API = 'https://api.github.com/'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirected message would arrive empty, and look delivered."""
    def redirect_request(self, *_):
        return None


class KeepToken(urllib.request.HTTPRedirectHandler):
    """A renamed repository redirects. The token goes along within the API only."""
    def redirect_request(self, *args):
        new = super().redirect_request(*args)
        if new and not new.full_url.startswith(API):
            new.remove_header('Authorization')
        return new


def fetch(url, data=None, headers=None):
    """With headers it is a message to deliver, which is not redirected, or a
    question to GitHub."""
    req = urllib.request.Request(url, data=data, headers=dict(headers or {}, **{'User-Agent': 'weewx-watcher'}))
    go = urllib.request.build_opener(KeepToken if url.startswith(API) else NoRedirect).open if headers else urllib.request.urlopen
    with go(req, timeout=20) as r:
        return r.read(MAX_BYTES)


def with_token(token, get=fetch):
    """get, but asking GitHub's API with the token. Without it when GitHub refuses
    it, as a token can expire and some owners do not allow them."""
    refused = []

    def ask_with(url, data=None):
        if url.startswith(API) and not refused:
            try:
                return get(url, headers={'Authorization': 'Bearer ' + token})
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    refused.append(True)
                    log.warning('GitHub refused the token, so it is not used. It may have expired. Run --setup github again.')
                elif e.code not in (403, 429):
                    raise
        return get(url, data)
    return ask_with


def _maybe(get, url):
    """The answer, or None when there is no such page. Other failures raise."""
    try:
        return get(url)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def latest(source, get=fetch):
    """{version, page, archive}: the newest stable version, where to read about it,
    and a file weectl can install, or None for any that is not known."""
    kind, _, where = source.partition(':')
    if kind == 'github' and re.fullmatch(r'[\w.-]+/[\w.-]+', where):
        api, page = 'https://api.github.com/repos/' + where, 'https://github.com/' + where
        raw = 'https://raw.githubusercontent.com/%s/%%s/install.py' % where
        release = json.loads(_maybe(get, api + '/releases/latest') or b'{}')
        # as git itself lists them: without a token the API allows only 60 requests an hour
        refs = _maybe(get, page + '.git/info/refs?service=git-upload-pack') or b''
        tags = sorted(set(re.findall(r'refs/tags/([^\s^\0]+)', refs.decode('utf-8', 'replace'))))
        text = None if release else _maybe(get, raw % 'HEAD')
        head = read_source((text or b'').decode('utf-8', 'replace'))[1]
        best = newest([release.get('tag_name')] + tags + [head])
        if best is None and parse(head):        # its author offers nothing but a test version
            best = head
        # a number in the installer that no release bears says nothing
        tagged = newest(tags) if best == head and head not in tags else None
        if tagged and parse(tagged) != parse(head):
            old = read_source((_maybe(get, raw % tagged) or b'').decode('utf-8', 'replace'))[1] if re.fullmatch(r'[\w.+-]{1,60}', tagged) else None
            if old and parse(old) == parse(head):
                best = tagged
        if best is None:
            return {'version': None, 'page': page, 'archive': None}
        out, at = {'version': plain(best), 'page': page, 'archive': None}, 'HEAD'
        if best == release.get('tag_name') or best in tags:
            # it goes into a command to copy, so nothing a shell could act on
            at = best if re.fullmatch(r'[A-Za-z0-9_.+-]{1,60}', best) else None
        if best == release.get('tag_name') and at:
            out['page'] = '%s/releases/tag/%s' % (page, at)
            files = [f.get('browser_download_url') or '' for f in release.get('assets') or []]
            files = [f for f in files if re.fullmatch(re.escape(page) + r'/releases/download/[A-Za-z0-9_./+-]{1,150}\.(zip|tar\.gz|tgz)', f) and '..' not in f]
            if len(files) == 1:
                out['archive'] = files[0]
        if at and not out['archive']:
            out['archive'] = '%s/archive/%s.zip' % (page, at if at == 'HEAD' else 'refs/tags/' + at)
        if at and at != 'HEAD':
            text = _maybe(get, raw % at)
            if text is None and '/archive/' in (out['archive'] or ''):
                out['archive'] = None       # not laid out for weectl
            says = read_source((text or b'').decode('utf-8', 'replace'))[1]
            if parse(says) and parse(best) != parse(says):
                out['installer'] = plain(says)      # its author forgot to raise it
        return out
    if kind == 'zip' and re.fullmatch(r'https://[\w./+%~-]+', where):
        page = re.sub(r'/raw/.*', '', where)
        data, out = _maybe(get, where), {'version': None, 'page': page, 'archive': None}
        if data is None:
            return out
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            files = [i for i in z.infolist() if i.filename.endswith('.py') and i.file_size < MAX_SOURCE]
            files.sort(key=lambda i: not i.filename.endswith('install.py'))
            for i in files:
                v = newest([read_source(z.read(i).decode('utf-8', 'replace'))[1]])
                if v:
                    out['version'] = plain(v)
                    break
            if any(re.fullmatch(r'([^/]+/)?install\.py', i.filename) for i in files):
                out['archive'] = where
        return out
    folder = re.fullmatch(r'([\w.-]+/[\w.-]+)/([\w.-]+(?:/[\w.-]+)*)', where)
    if kind == 'github' and folder and '..' not in where:
        # part of something larger: its releases and tags are numbered for the whole, so
        # they only say where to look, which is not at what has yet to be released
        repo, path = folder.groups()
        at = json.loads(_maybe(get, 'https://api.github.com/repos/%s/releases/latest' % repo) or b'{}').get('tag_name')
        if not at:
            refs = _maybe(get, 'https://github.com/%s.git/info/refs?service=git-upload-pack' % repo) or b''
            at = newest(re.findall(r'refs/tags/([^\s^\0]+)', refs.decode('utf-8', 'replace')))
        for at in [at] * bool(re.fullmatch(r'[\w.+-]{1,60}', at or '', re.A)) + ['HEAD']:
            text = _maybe(get, 'https://raw.githubusercontent.com/%s/%s/%s/install.py' % (repo, at, path))
            if text is not None:
                break
        return {'version': plain(read_source((text or b'').decode('utf-8', 'replace'))[1]),
                'page': 'https://github.com/%s/tree/%s/%s' % (repo, at, path), 'archive': None}
    raise ValueError('source not understood')


SECURITY = re.compile(r'(?i)(?<![a-z0-9])(CVE-\d{4}-\d+|GHSA-\w+|security|insecure(ly)?|vulnerab[a-z]+|exploit(s|ed|able)?|xss|csrf|ssrf|rce'
                      r'|cross[ -]site|remote[ -]code|arbitrary[ -]code|denial[ -]of[ -]service'
                      r'|(path|directory)[ -]traversal|(sql|code|command|shell|script|html)[ -]injection)(?![a-z0-9])')
NOT_NEWS = r'(?i)#+\s*(distributions?|downloads?|install(ation)?( instructions)?|how to install|assets)\s*:?[\s#]*$'
THANKS = r'(?mi)^#+\s*(?:(?:new )?contributors|thanks|thank you|acknowledge?ments)\s*[:!]?[\s#]*$'


def gist(notes):
    """The start of an author's release notes, as a few plain lines for a phone:
    without headings, code, addresses and thanks."""
    t = str(notes or '')[:20000].replace('\r', '')
    t = re.sub(r'(?ms)^[ \t]*(```|~~~)[^`\n]*$.*?(^[ \t]*\1[^\n]*$|\Z)|<!--.*?-->', '', t)
    t = re.split(THANKS, t)[0]
    parts, new, skip = [], True, False
    for line in t.split('\n'):
        if line.startswith('#'):            # how to get it is not news
            skip = bool(re.match(NOT_NEWS, line))
        if skip or re.match(r'\s*(```|~~~)', line):
            continue
        bullet = re.match(r'\s*([-*+•]|\d+[.)])\s+', line)
        line = line[bullet.end():] if bullet else line.strip()
        only_link = re.fullmatch(r'\s*\[(#?\d+|https?://[^\]]*|[\w.+-]+\.(zip|gz|tgz|deb|rpm|whl))\]\([^)]*\)[\s.]*', line)
        line = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', line)
        line = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', line)
        line = re.sub(r'\s+by @[\w-]+ in https?://\S+', '', line)
        line = re.sub(r'<?https?://\S+|</?[a-zA-Z][^<>]*>|\*\*|__|`', '', line)
        line = ' '.join(''.join(c for c in line if unicodedata.category(c)[0] != 'C' or c in '\t').split())
        if not line or only_link or re.match(r'#|[-=*_]{3,}$', line) or re.match(r'(?i)full changelog', line) \
                or new and not bullet and len(line) <= 40 and line.endswith(':'):
            new = True                      # nothing, or a heading
            continue
        if bullet or new or not parts:
            parts.append(('- ' if bullet else '') + line)
        else:                               # a sentence that was wrapped
            parts[-1] += ' ' + line
        new = False
        if sum(map(len, parts)) > 600:
            break
    out = ''
    for p in parts:
        if len(out) + len(p) > 280:
            if len(out) < 120:
                out += '\n' + p[:280 - len(out)].rsplit(' ', 1)[0].rstrip(' ,;:-')
            return out.strip().rstrip(':') + ' …'
        out += '\n' + p
    return out.strip()


def news(source, old, new, get=fetch):
    """(gist of the newest notes, versions whose notes mention security), over
    all releases since the installed one. Raises when they cannot be read."""
    since = []
    for page in range(1, 6):
        answer = json.loads(_maybe(get, 'https://api.github.com/repos/%s/releases?per_page=100&page=%d' % (source.partition(':')[2], page)) or b'[]')
        found = [(plain(r.get('tag_name')), str(r.get('body') or '')) for r in answer if not r.get('draft') and not r.get('prerelease')]
        since += [(v, body) for v, body in found if v and is_newer(v, old) and not is_newer(v, new)]
        if len(answer) < 100 or any(v and parse(v) and not is_newer(v, old) for v, _ in found):
            break
    return next((gist(body) for v, body in since if parse(v) == parse(new)), ''), [v for v, body in since if SECURITY.search(body)]


def restart(exists=os.path.exists, read=_read):
    """The command that restarts WeeWX here, or None when that is not known."""
    if exists('/.dockerenv') or exists('/run/.containerenv'):
        return None
    unit = re.search(r'/system\.slice/(?:[^/\n]+\.slice/)?([\w@.-]*weewx[\w@.-]*)\.service', read('/proc/self/cgroup') or '')
    if unit:                                # what runs this very process
        return 'sudo systemctl restart ' + unit[1]
    if exists('/run/systemd/system'):
        known = any(exists(d + '/systemd/system/weewx.service') for d in ('/etc', '/lib', '/usr/lib'))
        return 'sudo systemctl restart weewx' if known else None
    mac = '/Library/LaunchDaemons/com.weewx.weewxd.plist'
    if exists(mac):
        return 'sudo launchctl unload %s\nsudo launchctl load %s' % (mac, mac)
    return 'sudo /etc/init.d/weewx stop\nsudo /etc/init.d/weewx start' if exists('/etc/init.d/weewx') else None


def place(config_path=None, module=None, python=sys.executable, exists=os.path.exists, read=_read):
    """How WeeWX was installed here, as the commands that suit it:
    {weewx, extension, restart, container}. module is where weewx itself is."""
    here = {'container': exists('/.dockerenv') or exists('/run/.containerenv'), 'restart': restart(exists, read)}
    module, quote = (module or '').replace('\\', '/'), shlex.quote
    if module.startswith('/usr/share/weewx/') or not module and exists('/usr/share/weewx'):
        usual, weectl = '/etc/weewx/weewx.conf', 'sudo weectl'
        here['weewx'] = 'sudo apt update && sudo apt install --only-upgrade weewx'
        if not exists('/var/lib/dpkg/info/weewx.list'):
            for tool in 'zypper update', 'dnf upgrade', 'yum update':
                if exists('/usr/bin/' + tool.split()[0]):
                    here['weewx'] = 'sudo %s weewx' % tool
                    break
    else:
        usual = None
        beside = os.path.dirname(python or '') + '/weectl'
        source = os.path.dirname(os.path.dirname(module)) + '/weectl.py'
        if module and not re.search('/(site|dist)-packages/', module) and exists(source):
            weectl, here['weewx'] = '%s %s' % (quote(python), quote(source)), None      # a copy from git
        else:                               # in full, as its environment may not be active
            weectl = quote(beside) if exists(beside) else 'weectl'
            here['weewx'] = (quote(python) if exists(beside) else 'python3') + ' -m pip install --upgrade weewx'
    here['extension'] = weectl + ' extension install '
    # with pip, the one who reads this may not be the user WeeWX runs as
    here['config'] = '' if not config_path or usual and os.path.realpath(config_path) == os.path.realpath(usual) \
        else ' --config=' + quote(config_path)
    return here


def command(item, here=None):
    """(command to copy or None, why there is none)."""
    here = here or place()
    if item['name'] == 'WeeWX':
        if here['container']:
            return None, 'WeeWX runs in a container, so use a newer image'
        return here['weewx'], None if here['weewx'] else 'WeeWX runs from a copy of its source, so update that'
    if item['note']:
        return None, 'update by hand: ' + item['note']
    if item.get('by_hand'):
        return None, 'copied in by hand, so replace the file yourself'
    if not item['archive']:
        return None, 'see the page for how to update'
    return here['extension'] + item['archive'] + here['config'], None


def check(items, get=fetch):
    """Adds state, latest, page and why to each item."""
    for i in items:
        i.update(state=UNKNOWN, latest=None, page=None, archive=None, why=None, retry=False)
        if not i['source']:
            i['why'] = 'not known where it is published'
            continue
        try:
            got = latest(i['source'], get)
            i['latest'], i['page'], i['archive'] = got['version'], got['page'], got['archive']
        except ValueError as e:             # includes an answer that is not JSON
            i['why'] = str(e) if str(e) == 'source not understood' else 'unexpected answer'
        except Exception as e:
            limit = isinstance(e, urllib.error.HTTPError) and e.code in (403, 429)
            i['why'] = 'too many requests for now, try again in an hour' if limit \
                else 'could not be reached (%s)' % type(e).__name__
            i['retry'] = True
        else:
            if not i['latest']:
                i['why'] = 'no version published'
            elif not parse(i['version']):
                i['why'] = 'installed version not known; latest is ' + i['latest']
            elif got.get('installer') and not i.get('true') and (
                    parse(got['installer']) == parse(i['version'])
                    or is_newer(i['latest'], i['version']) and not is_newer(got['installer'], i['version'])):
                # it would say so for ever, also after updating
                i['why'] = '%s is out, but its installer still says %s, so there is no telling which you have' % (
                    i['latest'], got['installer'])
            else:
                i['state'] = UPDATE if is_newer(i['latest'], i['version']) else CURRENT
                if i['state'] == UPDATE and re.fullmatch('github:[^/]+/[^/]+', i['source']):
                    try:
                        i['gist'], i['security'] = news(i['source'], i['version'], i['latest'], get)
                    except Exception:       # the update itself is told, and this looked at again
                        i['unread'] = True
    return items


UNREAD = 'The release notes could not be read'


def warning(item):
    return 'The release notes mention security (%s)' % ', '.join(item['security'][:5])


def report(items, here=None):
    """Lines for the log or the terminal."""
    here = here or place()
    groups = (('Update available', lambda i: i['state'] == UPDATE and i['used']),
              ('Update available, but switched off here', lambda i: i['state'] == UPDATE and not i['used']),
              ('Up to date', lambda i: i['state'] == CURRENT),
              ('Could not check', lambda i: i['state'] == UNKNOWN and not (i.get('loose') and not i['source'])))
    for title, wanted in groups:
        rows = [i for i in items if wanted(i)]
        if rows and title == 'Up to date':
            yield title + ': ' + ', '.join('%s %s' % (i['name'], i['version']) for i in rows)
        elif rows:
            for i in rows:
                yield '%s: %s %s' % (title, i['name'], '%s -> %s  %s' % (i['version'], i['latest'], i['page'])
                                     if i['state'] == UPDATE else '%s, %s' % (i['version'] or '', i['why']))
                if i['state'] == UPDATE:
                    if i.get('security'):
                        yield '    ' + warning(i)
                    if i.get('unread'):
                        yield '    ' + UNREAD
                    cmd, why = command(i, here)
                    yield '    ' + (cmd or why)
    loose = [i['name'] for i in items if i.get('loose') and not i['source']]
    if loose:
        yield 'Copied in by hand, so not checked: ' + ', '.join(loose)


# ---- telegram ---------------------------------------------------------------

def telegram(token, method, get=fetch, **params):
    """The address carries the token, so an error passes on its type only."""
    try:
        d = json.loads(get('https://api.telegram.org/bot%s/%s' % (token, method),
                           urllib.parse.urlencode(params).encode()))
    except Exception as e:
        code = ' %d' % e.code if isinstance(e, urllib.error.HTTPError) else ''
        raise RuntimeError('Telegram: ' + type(e).__name__ + code) from None
    if not d.get('ok'):
        raise RuntimeError('Telegram refused the request')
    return d['result']


def messages(items, title=None, here=None):
    """Telegram HTML, in as many messages as the size limit needs. A command
    is copied by tapping it."""
    e, blocks, here = html.escape, [], here or place()
    for i in sorted(items, key=lambda i: not i.get('security')):
        cmd, why = command(i, here)
        blocks.append('\n'.join(filter(None, [
            '<b>%s</b> %s → %s%s' % (e(i['name']), e(i['version']), e(i['latest']), '' if i['used'] else ' (switched off)'),
            e(i.get('about') or ''),
            '⚠ <b>%s</b>' % e(warning(i)) if i.get('security') else '',
            UNREAD + ' now, so Watcher will look again. You will hear if they mention security.' if i.get('unread') else '',
            'From the author’s notes:\n' + e(i['gist']) if i.get('gist') else '',
            '<a href="%s">%s</a>' % (e(i['page'], quote=True), 'What’s new' if '/releases/' in i['page'] else 'Project page'),
            '<pre>%s</pre>' % e(cmd) if cmd else '⚠ ' + e(why)])))
    title = title or ('1 WeeWX update available' if len(items) == 1 else '%d WeeWX updates available' % len(items))
    end = 'Nothing has been changed.'
    if not any(i.get('security') for i in items):
        end += ' Not every author says so when an update fixes a security problem.'
    if any(command(i, here)[0] for i in items):
        end += ' An update replaces the extension’s files, including any changes of your own. Restart WeeWX afterwards' \
               + (':\n<pre>%s</pre>' % e(here['restart']) if here['restart'] else '.')
        if here['container']:
            end += ' WeeWX runs in a container: what you update inside is usually lost when the container is made again.'
    out = ['<b>%s</b>' % title]
    for b in blocks + [end]:
        if len(out[-1]) + len(b) > 3800:
            out.append(b)
        else:
            out[-1] += '\n\n' + b
    return out


# ---- other ways to send ------------------------------------------------------
# Messages are written in Telegram's HTML (b, a and pre only) and turned into what
# each of these takes. Each gets its settings, the texts and a function to fetch with.

def as_text(text):
    text = re.sub(r'<a href="([^"]*)">(.*?)</a>', r'\2: \1', text)
    return html.unescape(re.sub(r'</?(?:b|pre)>', '', text))


def as_discord(text):
    out, code, link = '', False, ''
    for part in re.split(r'(<[^<>]+>)', text):
        if part in ('<pre>', '</pre>'):
            code = part == '<pre>'
            out += '```\n' if code else '\n```'
        elif part in ('<b>', '</b>'):
            out += '**'
        elif part.startswith('<a '):
            link = html.unescape(part[9:-2])
            out += '['
        elif part == '</a>':
            out += '](<%s>)' % link
        else:
            part = html.unescape(part)
            out += part.replace('```', "'''") if code else re.sub(r'([\\`*_~|\[\]<])', r'\\\1', part)
    return out


def pieces(texts, convert, limit, size=len):
    """Converted, in as few pieces as the limit allows, split between paragraphs
    or, when one is too long by itself, between lines."""
    out = []
    for block in '\n\n'.join(texts).split('\n\n'):
        block = convert(block)
        if out and size(out[-1] + '\n\n' + block) <= limit:
            out[-1] += '\n\n' + block
            continue
        while size(block) > limit:
            n = limit
            while size(block[:n]) > limit:
                n -= 1
            n = block.rfind('\n', 1, n) if block.rfind('\n', 1, n) > 0 else n
            out.append(block[:n])
            block = block[n:].lstrip('\n')
        out.append(block)
    return out


def titled(texts):
    """(title, the rest), as plain text."""
    title, _, rest = as_text('\n\n'.join(texts)).partition('\n')
    return title if 'WeeWX' in title else 'WeeWX: ' + title, rest.strip() or title


def post(url, data, get, headers=None):
    if not re.match(r'https?://[^/\s]', url):
        raise RuntimeError('the address must start with http:// or https://')
    return get(url, json.dumps(data).encode(), headers=dict(headers or {}, **{'Content-Type': 'application/json'}))


def send_telegram(conf, texts, get):
    for t in texts:
        telegram(conf['token'], 'sendMessage', get, chat_id=conf['chat'], text=t, parse_mode='HTML',
                 disable_web_page_preview='true')


def send_ntfy(conf, texts, get):
    title, body = titled(texts)
    for t in pieces([body], str, 3800, lambda t: len(t.encode())):      # ntfy takes 4096 bytes
        answer = post(conf['server'], {'topic': conf['topic'], 'title': title, 'message': t}, get,
                      {'Authorization': 'Bearer ' + conf['token']} if conf.get('token') else None)
        try:
            ok = json.loads(answer).get('id')
        except (ValueError, AttributeError):
            ok = None
        if not ok:
            raise RuntimeError('that address is not an ntfy server')


def send_discord(conf, texts, get):
    for t in pieces(texts, as_discord, 1900):                           # Discord takes 2000
        post(conf['url'], {'content': t, 'allowed_mentions': {'parse': []}}, get)


def send_webhook(conf, texts, get):
    title, body = titled(texts)
    post(conf['url'], {'title': title, 'message': body}, get)


def send_email(conf, texts, _get=None):
    title, body = titled(texts)
    m = email.message.EmailMessage()
    m['Subject'], m['From'], m['To'] = title, conf['from'], conf['to']
    m['Date'] = email.utils.formatdate(localtime=True)
    m['Message-ID'] = email.utils.make_msgid(domain=conf['from'].rpartition('@')[2].strip('> ') or 'localhost')
    m.set_content(body)
    host, port, tls = conf['host'], int(conf['port']), ssl.create_default_context()
    here = host in ('localhost', '127.0.0.1', '::1')
    with smtplib.SMTP_SSL(host, port, timeout=20, context=tls) if port == 465 else smtplib.SMTP(host, port, timeout=20) as s:
        if port != 465 and not here:
            s.ehlo()
            if s.has_extn('starttls'):
                s.starttls(context=tls)
            elif conf.get('user'):
                raise RuntimeError('the mail server offers no encryption, so the password was not sent')
        if conf.get('user'):
            s.login(conf['user'], conf['password'])
        s.send_message(m)


WAYS = {'telegram': send_telegram, 'email': send_email, 'ntfy': send_ntfy, 'discord': send_discord, 'webhook': send_webhook}


def reason(e):
    """What went wrong, without the address or password an error can carry."""
    if type(e) is RuntimeError:             # one of our own
        return str(e)
    if isinstance(e, urllib.error.URLError) and isinstance(e.reason, Exception):
        e = e.reason
    code = getattr(e, 'code', None) or getattr(e, 'smtp_code', None)
    return type(e).__name__ + (' %d' % code if isinstance(code, int) else '')


# ---- a round ----------------------------------------------------------------

class Checker:
    def __init__(self, config, user_dir, weewx_version, get=fetch, clock=time.time):
        self.config, self.user_dir, self.weewx_version = config, user_dir, weewx_version
        self.get, self.clock = get, clock
        self.here = place(config.get('config_path'), getattr(weewx, '__file__', None))
        root = str(((config.get('DatabaseTypes') or {}).get('SQLite') or {}).get('SQLITE_ROOT') or 'archive')
        self.folder = os.path.join(str(config.get('WEEWX_ROOT') or os.path.dirname(os.path.dirname(user_dir))), root)
        self.state_file = os.path.join(self.folder, 'watcher.json')
        self.telegram_file = self.way_file('telegram')
        self.unsent_file, self.unsent_lock = os.path.join(self.folder, 'watcher-unsent.json'), threading.Lock()
        try:
            days = float((config.get('Watcher') or {}).get('interval_days', 7))
        except (TypeError, ValueError):
            days = 7
        self.interval = max(1, days) * DAY
        try:
            self.remind = max(0, float((config.get('Watcher') or {}).get('remind_days', REMIND / DAY))) * DAY
        except (TypeError, ValueError):
            self.remind = REMIND

    def way_file(self, name):
        return os.path.join(self.folder, 'watcher-%s.json' % name)

    def ways(self):
        """{name: settings} of what is set up."""
        found = {n: self.load(self.way_file(n)) for n in WAYS}
        return {n: conf for n, conf in found.items() if conf}

    def load(self, path):
        try:
            d = json.loads(_read(path) or '{}')
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def save(self, path, data):
        """Private, and owned like the folder, so WeeWX can read what root wrote."""
        root = hasattr(os, 'geteuid') and os.geteuid() == 0
        if not os.path.isdir(self.folder):      # WeeWX has not run yet
            os.makedirs(self.folder)
            if root:
                own = os.stat(os.path.dirname(self.folder.rstrip('/')))
                os.chown(self.folder, own.st_uid, own.st_gid)
        tmp = path + '.tmp'
        if os.path.exists(tmp):
            os.remove(tmp)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as f:
            json.dump(data, f)
        if root:
            own = os.stat(self.folder)
            os.chown(tmp, own.st_uid, own.st_gid)
        os.replace(tmp, path)

    def due(self):
        nxt, now = self.load(self.state_file).get('next'), self.clock()
        # a time too far ahead means the clock was wrong when it was written
        return not isinstance(nxt, (int, float)) or now >= nxt or nxt - now > 2 * self.interval

    def look(self):
        weewx = {'name': 'WeeWX', 'version': plain(self.weewx_version), 'source': WEEWX, 'used': True, 'note': None, 'about': 'The weather station software itself'}
        token = self.load(self.way_file('github')).get('token')
        return check([weewx] + installed(self.user_dir, self.config), with_token(token, self.get) if token else self.get)

    def send(self, texts):
        """True when delivered, None when nothing is set up. When it arrives one
        way but not another, the other is tried again later by itself."""
        ways = self.ways()
        failed = [n for n, conf in ways.items() if not self.deliver(n, conf, texts)]
        if ways and len(failed) == len(ways):
            return False                    # the caller tries again
        if failed:
            with self.unsent_lock:
                unsent = self.load(self.unsent_file)
                for n in failed:
                    unsent[n] = ((unsent.get(n) or []) + [{'at': self.clock(), 'texts': texts}])[-20:]
                self.save(self.unsent_file, unsent)
        return True if ways else None

    def deliver(self, name, conf, texts):
        try:
            WAYS[name](conf, texts, self.get)
            return True
        except Exception as e:
            log.error('message not sent by %s: %s', name, reason(e))
            return False

    def resend(self):
        """What one of the ways missed. Given up after three days."""
        ways = self.ways()
        for name, waiting in self.load(self.unsent_file).items():
            for m in waiting:
                fresh = name in ways and 0 <= self.clock() - m['at'] < 3 * DAY
                if fresh and not self.deliver(name, ways[name], m['texts']):
                    break
                with self.unsent_lock:      # more may have been added meanwhile
                    unsent = self.load(self.unsent_file)
                    unsent[name] = [x for x in unsent.get(name) or [] if x != m]
                    self.save(self.unsent_file, {n: v for n, v in unsent.items() if v})

    def run(self):
        """Check, log, and message: once for a new version, once more if it is
        left for a month (remind_days), and once when something cannot be reached for weeks."""
        state, now = self.load(self.state_file), self.clock()
        told, silent = ({k: v for k, v in (state.get(n) or {}).items() if isinstance(v, dict)} for n in ('told', 'silent'))
        items = self.look()
        for line in report(items, self.here):
            log.log(logging.WARNING if line.startswith('Update available') else logging.INFO, line)
        due = [i for i in items if i['state'] == UPDATE]
        fresh = [i for i in due if told.get(i['name'], {}).get('version') != i['latest']]
        # told before, when their notes could not be read
        read = [i for i in due if i not in fresh and told[i['name']].get('unread') and not i.get('unread')]
        secure = [i for i in read if i.get('security')]
        late = [i for i in due if self.remind and i not in fresh and i not in secure and not told[i['name']].get('reminded')
                and now - told[i['name']].get('at', now) >= self.remind]
        silent = {i['name']: silent.get(i['name']) or {'since': now} for i in items if i['retry']}
        lost = [n for n, v in silent.items() if not v.get('told') and now - v['since'] >= BROKEN]
        sent = []
        if fresh:
            sent.append(self.send(messages(fresh, here=self.here)))
            if sent[-1]:
                told.update((i['name'], dict({'version': i['latest'], 'at': now}, **({'unread': True} if i.get('unread') else {}))) for i in fresh)
        if secure:
            sent.append(self.send(messages(secure, 'Security mentioned in a WeeWX update', self.here)))
        for i in read:
            if i not in secure or sent[-1]:
                del told[i['name']]['unread']
        if late:
            sent.append(self.send(messages(late, 'Still to update', self.here)))
            if sent[-1]:
                for i in late:
                    told[i['name']]['reminded'] = True
        if lost:
            sent.append(self.send(['<b>WeeWX update check</b>\n\nNo answer for three weeks about: %s. '
                                   'They may be out of date.' % html.escape(', '.join(lost))]))
            if sent[-1]:
                for n in lost:
                    silent[n]['told'] = True
        # after a failure, tomorrow rather than next week
        unread = any(told.get(i['name'], {}).get('unread') and now - told[i['name']].get('at', now) < 7 * DAY for i in due)
        again = DAY if silent or unread or False in sent else self.interval
        self.save(self.state_file, {'next': now + again, 'told': told, 'silent': silent})
        return items


# ---- errors in the log -------------------------------------------------------

def secrets(config):
    """Every password, key and the like in weewx.conf."""
    out = set()
    for k in config:
        v = dict.__getitem__(config, k)     # as written: ConfigObj would try to fill in a %(name)s
        if hasattr(v, 'items'):
            out |= secrets(v)
        elif re.search(r'passw|passphrase|passkey|(^|_)pass$|secret|token|key$|pwd|app_?id$|auth$', str(k), re.I):
            items = _list(v)
            out |= {i for i in items + [','.join(items), ', '.join(items), str(v)]
                    if len(i) >= 3 and i.lower() not in ('true', 'false', 'none', 'yes')}
    return out


def clean(text, hidden=()):
    """Without anything private: an address keeps only its site."""
    t = ' '.join(str(text)[:2000].split())
    for h in sorted(hidden, key=len, reverse=True):
        for form in {h, urllib.parse.quote(h, safe='')}:
            # a short one may also be part of an ordinary word
            t = t.replace(form, '***') if len(h) >= 6 else re.sub(r'(?<!\w)%s(?!\w)' % re.escape(form), '***', t)
    t = re.sub(r'(\w+://)(?:[^\s\'"<>]*@)?([\w.:\[\]-]+)[^\s\'"<>]*', r'\1\2/…', t)
    t = re.sub(r'\?[^\s\'"<>]*=[^\s\'"<>]*', '?…', t)
    t = re.sub(r'(?i)\b((?:proxy-)?authorization|bearer)\b[\s:=]+(?:(?:bearer|basic)\s+)?[^\s,]+', r'\1 ***', t)
    t = re.sub(r'(?i)([\w-]*(?:passw(?:or)?d|passphrase|passkey|secret|token|appid|api_?key|_key|pwd)[\'"]?\s*[=:]\s*)'
               r'("[^"]*(?:"|$)|\'[^\']*(?:\'|$)|[^\s,;&]+)', r'\1***', t)
    t = re.sub(r'\b(?=\w*\d)(?=\w*[A-Za-z])\w{20,}\b', '***', t)
    return t if len(t) <= 300 else t[:299] + '…'


class Errors(logging.Handler):
    """Gathers the errors WeeWX logs, and passes on those that keep happening.
    One that stops WeeWX is passed on at once. The rest is a few words of memory
    for each, as this runs wherever something is logged."""

    def __init__(self, checker, clock=time.time):
        super().__init__(logging.ERROR)
        self.checker, self.clock = checker, clock
        section = (checker.config.get('Watcher') or {}).get('errors') or {}
        try:
            self.after = max(1, int(section.get('after', 10)))
        except (TypeError, ValueError):
            self.after = 10
        self.ignore = [i.lower() for i in _list(section.get('ignore'))]
        self.hidden = secrets(checker.config)
        self.file = os.path.join(checker.folder, 'watcher-errors.json')
        self.seen, self.last = {}, {}       # by message; by thread, for the lines that follow
        self.told = {k: v for k, v in checker.load(self.file).items() if isinstance(v, (int, float))}
        self.wait, self.wait_ok, self.wake = 0, True, threading.Event()
        self.sending = threading.Lock()

    def emit(self, record):
        try:
            if record.name == __name__:     # a message that cannot be sent is not news to send
                return
            text = record.getMessage()
            if not text.strip() or text.startswith('Keyboard interrupt'):
                return
            if text[0].isspace() or text.startswith('***'):     # WeeWX's way to say more about the last one
                self._more(record.thread, text.strip(' *\t\n'))
                return
            if record.exc_info and record.exc_info[1]:
                more = '%s: %s' % (type(record.exc_info[1]).__name__, record.exc_info[1])
            else:
                more = ''
            if self._ignored(record.name + ' ' + text + ' ' + more):
                self.last.pop(record.thread, None)
                return
            key = self._key(record.name, text)
            if key not in self.seen and len(self.seen) >= 200:
                self.seen.pop(min(self.seen, key=lambda k: self.seen[k]['times'][-1]))
            e = self.seen.setdefault(key, {'times': collections.deque(maxlen=1000)})
            e.update(key=key, name=record.name, text=text, more=more, fatal=record.levelno >= logging.CRITICAL, stopped=False)
            e['times'].append(self.clock())
            if len(self.last) > 50:
                self.last.clear()
            self.last[record.thread] = e
            if e['fatal']:
                self.wake.set()
        except Exception:
            self.handleError(record)

    def _ignored(self, text):
        return any(i in text.lower() for i in self.ignore)

    @staticmethod
    def _key(*text):
        """The same but for numbers, such as the time, is the same error."""
        key = re.sub(r'\d+', '#', re.sub(r'0x[0-9a-fA-F]+', '#', ' '.join(text)))
        return hashlib.sha256(key.encode('utf-8', 'replace')).hexdigest()[:16]

    def _more(self, thread, text):
        e = self.last.get(thread)
        if not e or self.seen.get(e['key']) is not e:
            return
        if self._ignored(text):
            e['times'].pop()
            if not e['times']:
                del self.seen[e['key']]
            del self.last[thread]
            return
        if text.startswith('Exiting'):
            e['stopped'] = True
        if e['more']:
            return
        e['more'] = text
        if e['fatal']:                      # the first line can be the same for every cause
            when = e['times'].pop()
            if not e['times']:
                del self.seen[e['key']]
            key = self._key(e['name'], e['text'], text)
            times = self.seen[key]['times'] if key in self.seen else collections.deque(maxlen=1000)
            times.append(when)
            self.seen[key] = self.last[thread] = dict(e, key=key, times=times)

    def due(self):
        """[(key, error, how often in the last day)], and forgets what is over."""
        now, out = self.clock(), []
        self.acquire()
        try:
            for key, e in list(self.seen.items()):
                while e['times'] and not now - DAY < e['times'][0] <= now + 60:
                    e['times'].popleft()
                told = self.told.get(key)
                if not e['times']:
                    del self.seen[key]
                elif (told is None or not 0 <= now - told < DAY) and (e['fatal'] or len(e['times']) >= self.after):
                    out.append((key, dict(e), len(e['times'])))
        finally:
            self.release()
        return sorted(out, key=lambda x: (not x[1]['stopped'], not x[1]['fatal'], -x[2]))

    def message(self, due):
        esc = html.escape
        title = 'WeeWX stopped with an error' if any(e['stopped'] for _, e, _ in due) else \
            'Serious WeeWX error' if due[0][1]['fatal'] else 'WeeWX errors'
        out, left = '<b>%s</b>' % title, len(due)
        for _, e, n in due:
            times = '' if n == 1 else ' (%s times in the last day)' % ('1000 or more' if n >= 1000 else n)
            block = '\n\n<b>%s</b>%s\n%s' % (
                esc(re.sub(r'^(user|weewx)\.', '', e['name'])[:60].replace('__main__', 'WeeWX')), times,
                esc('\n'.join(clean(t, self.hidden) for t in (e['text'], e['more']) if t)))
            if left < len(due) and len(out) + len(block) > 3800:        # Telegram takes 4096
                break
            out, left = out + block, left - 1
        return out + ('\n\nAnd %d more, see the WeeWX log.' % left if left else '')

    def flush_due(self):
        """Sends what is due, all in one message, unless one was just sent."""
        with self.sending:
            self._flush_due()

    def _flush_due(self):
        now, due = self.clock(), self.due()
        if not due or (0 < self.wait - now <= GAP and not (due[0][1]['fatal'] and self.wait_ok)):
            return
        sent = self.checker.send([self.message(due)])
        self.wait, self.wait_ok = now + GAP, sent is True
        if sent:
            self.told = {k: v for k, v in self.told.items() if 0 <= now - v < DAY}
            self.told.update((k, now) for k, _, _ in due)
            self.checker.save(self.file, self.told)     # so that a restart does not repeat it

    def last_words(self):
        """WeeWX is exiting: what stopped it cannot wait for the thread."""
        try:
            if any(e['fatal'] for _, e, _ in self.due()):
                self.flush_due()
        except Exception:
            pass                            # it is in the log

    def work(self):
        while True:
            if self.wake.wait(60):
                self.wake.clear()
                time.sleep(2)               # for the lines that follow
            try:
                self.flush_due()
            except Exception as e:
                log.error('errors not sent: %s', type(e).__name__)


# ---- sensors -----------------------------------------------------------------

def span(seconds):
    m = int(seconds // 60)
    n, unit = (m, 'minute') if m < 60 else (m // 60, 'hour') if m < 2880 else (m // 1440, 'day')
    return '%d %s%s' % (n, unit, '' if n == 1 else 's')


class Sensors:
    """Says when a sensor that reports regularly stops, and when it is back. It
    goes by the station's own archive, so there is nothing to list."""

    def __init__(self, checker, archive, clock=time.time, steady=time.monotonic):
        """archive() gives a context with (columns, table, function to run SQL)."""
        self.checker, self.archive, self.clock, self.steady = checker, archive, clock, steady
        section = (checker.config.get('Watcher') or {}).get('sensors') or {}
        self.quiet = self._minutes(section.get('quiet_minutes'), 60)
        self.own = {k: self._minutes(v, self.quiet / 60) for k, v in (section.get('minutes') or {}).items()}
        self.also, self.ignore = set(_list(section.get('also'))), set(_list(section.get('ignore')))
        self.file = os.path.join(checker.folder, 'watcher-sensors.json')
        saved = checker.load(self.file)
        self.told, self.back = ({k: v for k, v in (saved.get(n) or {}).items() if isinstance(v, (int, float))} for n in ('told', 'back'))
        self.started, self.newest, self.watching, self.wait = clock(), None, None, 0
        self.arrived = (None, steady())     # the newest record, and when it came by a clock nobody sets

    @staticmethod
    def _minutes(value, default):
        try:
            return max(1, float(value)) * 60
        except (TypeError, ValueError):
            return default * 60

    def look(self):
        """(gone, back): {name: (when it was last heard, reading or time away)}."""
        now, gone, back = self.clock(), {}, {}
        with self.archive() as (columns, table, sql):
            newest, step = (sql('SELECT dateTime, `interval` FROM %s WHERE dateTime <= ? ORDER BY dateTime DESC LIMIT 1'
                                % table, (now + 60,)) or [(None, 5)])[0]
            step = (step or 5) * 60
            if newest != self.arrived[0]:
                self.arrived = (newest, self.steady())
            # no records at all: the station, not a sensor
            if 'station' in self.told:
                if newest and newest > self.told['station']:
                    back['station'] = (newest, newest - self.told['station'])
            elif self.steady() - self.arrived[1] >= max(self.quiet, 3 * step):
                gone['station'] = (newest or self.started, None)
            if newest is None or newest == self.newest:
                return gone, back
            names = [c for c in columns if re.fullmatch(r'\w+', c) and c not in self.ignore
                     and (MEASURED.fullmatch(c) or c in self.also)]
            if not names:
                return gone, back
            heard = 'CASE WHEN `%s` IS NOT NULL THEN dateTime END'
            row = sql('SELECT COUNT(*), MIN(dateTime), %s FROM %s WHERE dateTime > ? AND dateTime <= ?' % (
                ', '.join('COUNT(`%s`), MIN(%s), MAX(%s)' % (n, heard % n, heard % n) for n in names), table),
                (newest - 7 * DAY, newest))[0]
            records, start, watching = row[0], row[1], []
            for n, count, first, last in zip(names, row[2::3], row[3::3], row[4::3]):
                if n in self.told:
                    # recorded time, not one stray reading
                    if last and last > self.told[n] and self._recorded(sql, table, self.told[n], newest, n) >= min(900, 3 * step):
                        first = sql('SELECT MIN(dateTime) FROM %s WHERE dateTime > ? AND `%s` IS NOT NULL' % (table, n),
                                    (self.told[n],))[0][0]
                        back[n] = (first, first - self.told[n])
                    continue
                # a day of data, and there at least half of the time, unless it was known and is just back
                if not count or newest - self.back.get(n, 0) >= 7 * DAY and (
                        last - first < DAY - step or count < 0.5 * records * (last - first) / max(newest - start, 1)):
                    continue
                watching.append(n)
                limit = max(self.own.get(n, self.quiet), 3 * step)
                # time without any records does not count against a sensor
                if newest - last >= limit and self._recorded(sql, table, last, newest) >= limit:
                    gone[n] = (last, sql('SELECT `%s` FROM %s WHERE dateTime = ?' % (n, table), (last,))[0][0])
        self.newest = newest
        if watching != self.watching:
            self.watching = watching
            log.info('watching sensors: %s', ', '.join(watching) or 'none yet, a day of data is needed')
        return gone, back

    @staticmethod
    def _recorded(sql, table, after, until, name=None):
        return 60 * (sql('SELECT SUM(`interval`) FROM %s WHERE dateTime > ? AND dateTime <= ?%s'
                         % (table, ' AND `%s` IS NOT NULL' % name if name else ''), (after, until))[0][0] or 0)

    def round(self):
        now = self.clock()
        if 0 < self.wait - now <= GAP:
            return
        gone, back = self.look()
        if not gone and not back:
            return
        parts = []
        if gone:
            lines = ['The whole station: no weather data for ' + span(self.steady() - self.arrived[1])] if 'station' in gone else []
            lines += ['%s: nothing for %s, last reading %s' % (n, span(now - t), '%.4g' % v if isinstance(v, (int, float)) else v)
                      for n, (t, v) in gone.items() if n != 'station']
            parts.append(('Gone quiet', lines))
        if back:
            parts.append(('Back again', ['%s, after %s' % ('The whole station' if n == 'station' else n, span(away))
                                         for n, (_, away) in back.items()]))
        for title, lines in parts:
            for line in lines:
                log.log(logging.WARNING if title == 'Gone quiet' else logging.INFO, '%s: %s', title.lower(), line)
        if self.checker.send(['\n\n'.join('<b>%s</b>\n%s' % (t, html.escape('\n'.join(ls))) for t, ls in parts)]) is False:
            self.wait, self.newest = now + GAP, None        # look again then
            return
        self.told.update((n, t) for n, (t, _) in gone.items())
        for n, (t, _) in back.items():
            del self.told[n]
            self.back[n] = t
        self.back = {n: t for n, t in self.back.items() if now - t < 8 * DAY}
        self.checker.save(self.file, {'told': self.told, 'back': self.back})

    def work(self):
        while True:
            time.sleep(60)
            try:
                self.round()
            except Exception as e:
                log.warning('sensors not checked: %s: %s', type(e).__name__, e)
                time.sleep(GAP)


try:
    import weewx
    import weewx.manager
    from weewx.engine import StdService
except ImportError:                     # run by hand
    weewx = None
else:
    class Watcher(StdService):
        """Looks at the clock with each archive record; the work is done apart."""

        def __init__(self, engine, config_dict):
            super().__init__(engine, config_dict)
            try:
                self.start(config_dict)
            except Exception:               # never a reason for WeeWX not to run
                log.exception('not everything could be started')

        def start(self, config_dict):
            if not _on((config_dict.get('Watcher') or {}).get('enable')):
                log.info('switched off')
                return
            self.checker = Checker(config_dict, os.path.dirname(os.path.abspath(__file__)), weewx.__version__)
            self.job, self.next_look = None, 0
            self.bind(weewx.NEW_ARCHIVE_RECORD, self.tick)
            log.info('version %s, checking every %g days', VERSION, self.checker.interval / DAY)
            if _on(((config_dict.get('Watcher') or {}).get('errors') or {}).get('enable'), False):
                self.watch_errors()
            if _on(((config_dict.get('Watcher') or {}).get('sensors') or {}).get('enable'), False):
                self.watch_sensors()

        def watch_sensors(self):
            if any(t.name == 'watcher-sensors' for t in threading.enumerate()):
                return                      # WeeWX only restarted its engine
            config = self.checker.config
            binding = (config.get('StdArchive') or {}).get('data_binding', 'wx_binding')

            @contextlib.contextmanager
            def archive():                  # a connection of its own, open only while it looks
                with weewx.manager.open_manager_with_config(config, binding) as m:
                    yield m.sqlkeys, m.table_name, lambda sql, args=(): list(m.genSql(sql, args))
            threading.Thread(target=Sensors(self.checker, archive).work, name='watcher-sensors', daemon=True).start()

        def watch_errors(self):
            # stays when WeeWX restarts its engine, as the reason is logged after that
            if not any(isinstance(h, Errors) for h in logging.getLogger().handlers):
                errors = Errors(self.checker)
                logging.getLogger().addHandler(errors)
                atexit.register(errors.last_words)
                threading.Thread(target=errors.work, name='watcher-errors', daemon=True).start()
            ways = ', '.join(self.checker.ways())
            log.info('sending errors by ' + ways if ways else 'errors are not sent until messages are set up, see --setup')

        def tick(self, _event):
            now = time.time()
            if now < self.next_look or (self.job and self.job.is_alive()):
                return
            self.next_look = now + 3600     # also holds back a check that keeps failing
            if self.checker.due() or self.checker.load(self.checker.unsent_file):
                self.job = threading.Thread(target=self.work, name='watcher', daemon=True)
                self.job.start()

        def work(self):
            try:
                self.checker.resend()
                if self.checker.due():
                    self.checker.run()
            except Exception:
                log.exception('check failed')


# ---- by hand ----------------------------------------------------------------

def setup_telegram(checker):
    print('1. In Telegram, message @BotFather, send /newbot and follow the steps.\n'
          '2. Paste the token it gives you below. It is not shown.')
    token = getpass.getpass('Token: ').strip()
    bot = telegram(token, 'getMe')
    print('3. Now open https://t.me/%s and press Start (waiting two minutes).' % bot['username'])
    end = time.time() + 120
    while time.time() < end:
        chats = [u['message']['chat'] for u in telegram(token, 'getUpdates') if u.get('message')]
        if chats:
            chat = chats[-1]
            telegram(token, 'sendMessage', chat_id=chat['id'], text='WeeWX update messages will arrive here.')
            checker.save(checker.telegram_file, {'token': token, 'chat': chat['id']})
            # look again within the hour, so what is already out of date is sent
            checker.save(checker.state_file, dict(checker.load(checker.state_file), next=0))
            print('Connected to %s. A test message is on its way.' % (chat.get('first_name') or chat.get('title')))
            return 0
        time.sleep(3)
    print('No message arrived. Nothing was saved.')
    return 1


def ask(question, default=''):
    return input('%s%s: ' % (question, ' [%s]' % default if default else '')).strip() or default


def ask_ntfy(_config):
    print('ntfy sends to your phone, free and without an account. On ntfy.sh, anyone who knows\n'
          'the topic can read it, so keep the random one, or use a server of your own.')
    server = ask('Server', 'https://ntfy.sh').rstrip('/')
    topic = ask('Topic', 'weewx-' + os.urandom(8).hex())
    token = getpass.getpass('Access token, if the server needs one (not shown): ').strip()
    print('In the ntfy app, subscribe to %s%s' % (topic, '' if server == 'https://ntfy.sh' else ' on ' + server))
    return {'server': server, 'topic': topic, 'token': token}


def ask_discord(_config):
    print('In Discord, open the settings of a channel: Integrations, Webhooks, New Webhook, Copy Webhook URL.')
    return {'url': getpass.getpass('Paste it here (not shown): ').strip()}


def ask_webhook(_config):
    print('Watcher will POST {"title": ..., "message": ...} as JSON to this address.\n'
          'For Home Assistant, make an automation with a webhook trigger and use its address.')
    return {'url': getpass.getpass('Address (not shown): ').strip()}


def ask_email(config):
    # WeeWX's alarm example keeps the same details
    old = config.get('Alarm') or {}
    host, _, port = str(old.get('smtp_host') or '').partition(':')
    print('Use the details your email provider gives for sending. Gmail and some others need an app password.')
    out = {'host': ask('Mail server, such as smtp.gmail.com', host), 'port': ask('Port', port or '587')}
    if not out['host'] or not out['port'].isdigit():
        raise RuntimeError('a mail server and a port number are needed')
    out['user'] = ask('User name, empty if none is needed', str(old.get('smtp_user') or ''))
    out['password'] = getpass.getpass('Password (not shown): ') if out['user'] else ''
    out['from'] = ask('From address', str(old.get('from') or (out['user'] if '@' in out['user'] else '')))
    out['to'] = ask('To address', ', '.join(_list(old.get('mailto'))) or out['from'])
    if '@' not in out['from'] or '@' not in out['to']:
        raise RuntimeError('a from and a to address are needed')
    return out


ASK = {'email': ask_email, 'ntfy': ask_ntfy, 'discord': ask_discord, 'webhook': ask_webhook}
TEST = ['<b>Test message from WeeWX Watcher</b>\n\nWeeWX messages will arrive here.']


def setup_github(checker):
    print('On GitHub, open Settings, Developer settings, Personal access tokens, Fine-grained tokens,\n'
          'and make one for public repositories only. It needs no other permissions.')
    token = getpass.getpass('Token (not shown): ').strip()
    if not re.fullmatch(r'\w+', token, re.A):
        print('That is not a token. Nothing was saved.')
        return 1
    try:
        answer = json.loads(checker.get(API + 'rate_limit', headers={'Authorization': 'Bearer ' + token}))
        limit = answer['resources']['core']['limit']
    except Exception as e:
        refused = isinstance(e, urllib.error.HTTPError) and e.code == 401
        print('That did not work: %s. Nothing was saved.' % ('GitHub does not accept this token' if refused else reason(e)))
        return 1
    checker.save(checker.way_file('github'), {'token': token})
    print('The token is saved. GitHub allows %s requests an hour with it.' % limit)
    return 0


def setup(checker, name):
    if name == 'telegram':
        return setup_telegram(checker)
    if name == 'github':
        return setup_github(checker)
    conf = ASK[name](checker.config)
    try:
        WAYS[name](conf, TEST, checker.get)
    except Exception as e:
        print('That did not work: %s. Nothing was saved.' % reason(e))
        return 1
    checker.save(checker.way_file(name), conf)
    # look again within the hour, so what is already out of date is sent
    checker.save(checker.state_file, dict(checker.load(checker.state_file), next=0))
    print('A test message was sent and the settings are saved. If it does not arrive, run --setup %s again.' % name)
    return 0


def test(checker):
    ways, bad = checker.ways(), 0
    if not ways:
        print('Nothing is set up, or it needs sudo to read. See --setup.')
        return 1
    for name, conf in ways.items():
        try:
            WAYS[name](conf, TEST, checker.get)
            print('%s: sent' % name)
        except Exception as e:
            bad = 1
            print('%s: not sent, %s' % (name, reason(e)))
    return bad


def main():
    p = argparse.ArgumentParser(description='Says when WeeWX or an installed extension has a newer version.')
    p.add_argument('--config', default='/etc/weewx/weewx.conf' if os.path.exists('/etc/weewx/weewx.conf')
                   else os.path.expanduser('~/weewx-data/weewx.conf'))
    p.add_argument('--setup', choices=list(WAYS) + ['github'], help='set up a way to get messages, or a GitHub token for more requests')
    p.add_argument('--test', action='store_true', help='send a test message by each that is set up')
    p.add_argument('--telegram-setup', action='store_const', const='telegram', dest='setup', help=argparse.SUPPRESS)
    p.add_argument('--telegram-test', action='store_true', dest='test', help=argparse.SUPPRESS)
    a = p.parse_args()
    import configobj
    try:
        config = configobj.ConfigObj(a.config, encoding='utf-8', file_error=True)
    except PermissionError:
        print('Not allowed to read %s. Run it again with sudo.' % a.config)
        return 1
    except OSError:
        print('Could not read %s. Say where your weewx.conf is with --config.' % a.config)
        return 1
    config['config_path'] = os.path.abspath(a.config)
    config['WEEWX_ROOT'] = os.path.join(os.path.dirname(os.path.abspath(a.config)),
                                        os.path.expanduser(str(config.get('WEEWX_ROOT') or '')))
    version = weewx.__version__ if weewx else None
    if not version:
        try:
            version = subprocess.run(['weectl', '--version'], capture_output=True, text=True, timeout=30).stdout
        except OSError:
            pass
    checker = Checker(config, os.path.dirname(os.path.abspath(__file__)), version)
    try:
        if a.setup:
            return setup(checker, a.setup)
        if a.test:
            return test(checker)
    except RuntimeError as e:
        print(e)
        return 1
    except PermissionError:
        print('Not allowed to save the settings. Run it again with sudo.')
        return 1
    print('\n'.join(report(checker.look(), checker.here)))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit('\nStopped. Nothing was saved.')
