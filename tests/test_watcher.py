import io
import json
import logging
import contextlib
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'bin', 'user'))
import watcher as u  # noqa: E402

GH = 'https://api.github.com/repos/'
def refs(*names):
    return b''.join(b'003f%s refs/tags/%s\n003f%s refs/tags/%s^{}\n' % (b'a' * 40, n.encode(), b'b' * 40, n.encode()) for n in names)


TAGS = 'https://github.com/a/b.git/info/refs?service=git-upload-pack'
RAW = 'https://raw.githubusercontent.com/'


def web(pages):
    """A pretend internet; an address it lacks answers 404, an exception is raised."""
    def get(url, data=None):
        get.asked.append((url, data))
        v = pages.get(url)
        if v is None:
            raise urllib.error.HTTPError(url, 404, 'no', {}, None)
        if isinstance(v, Exception):
            raise v
        return v if isinstance(v, bytes) else json.dumps(v).encode()
    get.asked = []
    return get


@pytest.mark.parametrize('new, old, want', [
    ('0.8', '0.7', True), ('0.10', '0.9', True), ('2.0', '2', False), ('0.6', '0.6', False), ('0.6.7', '0.6.8', False),
    ('weewx-belchertown-3.2.3', '1.3.1', True), ('v5.6.0', '5.6.0', False), ('5.6.0', '5.6.0b2', True), ('1.0.1', '1', True)])
def test_which_is_newer(new, old, want):
    assert u.is_newer(new, old) is want


def test_test_versions_are_never_the_latest():
    assert u.newest(['v5.6.0b2', 'v5.5.1', 'nightly', None, '6.0-rc1']) == 'v5.5.1'
    assert u.newest(['3.4.0b1']) is None


@pytest.mark.parametrize('text, want', [
    ('X(version="0.7", name="windy")', ('windy', '0.7')),
    ('VERSION = "3.1"\nX(name="b", version=VERSION)', ('b', '3.1')),
    ('REQUIRED_VERSION = "3.7.0"\nDRIVER_VERSION = "0.2.0"', (None, '0.2.0')),
    ('X(version=work_it_out())', (None, None)), ('not python (', (None, None))])
def test_installers_are_read_not_run(text, want):
    assert u.read_source(text)[:2] == want


def test_the_latest_comes_from_releases_tags_or_the_installer():
    r, home = 'github:a/b', 'https://github.com/a/b'
    rel, tags = GH + 'a/b/releases/latest', TAGS
    file = home + '/releases/download/v2.2/b.zip'
    got = u.latest(r, web({rel: {'tag_name': 'v2.2', 'assets': [{'browser_download_url': file}]}, tags: refs('1.4')}))
    assert got == {'version': '2.2', 'page': home + '/releases/tag/v2.2', 'archive': file}
    # a tag nobody made a release for
    got = u.latest(r, web({rel: {'tag_name': 'v0.6.7'}, tags: refs('v0.6.8', 'v0.6.7'), RAW + 'a/b/v0.6.8/install.py': b'x'}))
    assert got == {'version': '0.6.8', 'page': home, 'archive': home + '/archive/refs/tags/v0.6.8.zip'}
    # tags that stopped long ago
    got = u.latest(r, web({tags: refs('0.3'), RAW + 'a/b/HEAD/install.py': b'X(version="0.8")'}))
    assert got == {'version': '0.8', 'page': home, 'archive': home + '/archive/HEAD.zip'}
    assert u.latest(r, web({}))['version'] is None


def test_an_extension_in_a_folder_of_something_larger():
    source, page = 'github:a/b/tools/weewx', 'https://github.com/a/b/tree/%s/tools/weewx'
    raw, rel = RAW + 'a/b/%s/tools/weewx/install.py', GH + 'a/b/releases/latest'
    p = {rel: {'tag_name': '4.2.5'}, TAGS: refs('test-424-1', '4.2.5', '4.2.6-beta.3'),
         GH + 'a/b/releases?per_page=100&page=1': [{'tag_name': '4.2.5', 'body': 'security'}],
         raw % '4.2.5': b'X(version="1.0.1")', raw % 'HEAD': b'X(version="1.0.2")'}
    # as it was released, not what is being worked on
    assert u.latest(source, web(p)) == {'version': '1.0.1', 'page': page % '4.2.5', 'archive': None}
    ahead, now, old = u.check([item(source=source, version=v) for v in ('1.0.2', '1.0.1', '1.0.0')], web(p))
    assert ahead['state'] == now['state'] == u.CURRENT and old['state'] == u.UPDATE and not old.get('security')
    # tags only, then neither, then a folder newer than the release
    tags = {TAGS: refs('v3', '4.0-beta.1'), raw % 'v3': b'X(version="0.9")', raw % 'HEAD': b'X(version="1.0.2")'}
    assert u.latest(source, web(tags))['version'] == '0.9'
    head = {raw % 'HEAD': b'X(version="1.0.2")'}
    for more in {}, {rel: {'tag_name': '1'}}, {rel: {'tag_name': 'v2;reboot'}}:
        assert u.latest(source, web(dict(head, **more))) == {'version': '1.0.2', 'page': page % 'HEAD', 'archive': None}
    assert u.latest('github:a/b/gone', web(p))['version'] is None
    for bad in 'github:a/b/../c', 'github:a/b/', 'github:a/b/x y':
        with pytest.raises(ValueError):
            u.latest(bad, web(p))


@pytest.mark.parametrize('release', [
    {'tag_name': 'v2;reboot'}, {'tag_name': 'v2$(id)'}, {'tag_name': 'v2'},
    {'tag_name': 'v2', 'assets': [{'browser_download_url': 'https://evil.example/b.zip'}]},
    {'tag_name': 'v2', 'assets': [{'browser_download_url': 'https://github.com/a/b/releases/download/v2/b.zip;id'}]}])
def test_nothing_unsafe_or_uninstallable_becomes_a_command(release):
    got = u.latest('github:a/b', web({GH + 'a/b/releases/latest': release}))
    assert got['version'] == '2' and got['archive'] is None


def test_the_request_limit_is_named():
    limit = urllib.error.HTTPError('u', 403, 'rate limit exceeded', {}, None)
    got, = u.check([item(source='github:a/b')], web({GH + 'a/b/releases/latest': limit}))
    assert got['state'] == u.UNKNOWN and got['retry'] and 'too many requests' in got['why']


def test_the_latest_inside_a_zip():
    def pack(*names):
        b = io.BytesIO()
        with zipfile.ZipFile(b, 'w') as z:
            for n in names:
                z.writestr(n, 'VERSION = "0.2.0"')
        return b.getvalue()
    url = 'https://example.org/r/raw/HEAD/x.zip'
    assert u.latest('zip:' + url, web({url: pack('x/a.py', 'x/install.py')})) \
        == {'version': '0.2.0', 'page': 'https://example.org/r', 'archive': url}
    assert u.latest('zip:' + url, web({url: pack('a.py')}))['archive'] is None      # a module alone


def item(**over):
    return dict({'name': 'windy', 'version': '0.7', 'latest': '0.8', 'page': 'https://p', 'archive': 'https://a.zip', 'note': None,
                 'used': True, 'about': 'Upload <data>', 'state': u.UPDATE}, **over)


PACKAGE, PIP = '/usr/share/weewx/weewx/__init__.py', '/home/sam/my env/lib/python3.13/site-packages/weewx/__init__.py'
SYSTEMD = ['/run/systemd/system', '/usr/lib/systemd/system/weewx.service']


def there(*files, module=PACKAGE, config=None, python='/usr/bin/python3', cgroup=None):
    return u.place(config, module, python, lambda p: p in files, lambda p: cgroup)


def test_commands():
    debian = there('/var/lib/dpkg/info/weewx.list', '/usr/bin/dnf', *SYSTEMD)
    assert u.command(item(), debian) == ('sudo weectl extension install https://a.zip', None)
    for over in ({'note': 'custom code'}, {'by_hand': True}, {'archive': None}):
        assert u.command(item(**over), debian)[0] is None


@pytest.mark.parametrize('files, want', [
    (['/var/lib/dpkg/info/weewx.list', '/usr/bin/dnf'], 'sudo apt update && sudo apt install --only-upgrade weewx'),
    (['/usr/bin/dnf', '/usr/bin/yum'], 'sudo dnf upgrade weewx'), (['/usr/bin/yum'], 'sudo yum update weewx'),
    (['/usr/bin/zypper', '/usr/bin/dnf'], 'sudo zypper update weewx')])
def test_each_package_system(files, want):
    assert u.command(item(name='WeeWX'), there(*files))[0] == want


def test_pip_works_without_its_environment():
    here = there('/home/sam/my env/bin/weectl', module=PIP, python='/home/sam/my env/bin/python3')
    assert u.command(item(), here)[0] == "'/home/sam/my env/bin/weectl' extension install https://a.zip"
    assert u.command(item(name='WeeWX'), here)[0] == "'/home/sam/my env/bin/python3' -m pip install --upgrade weewx"


def test_a_copy_from_git():
    here = there('/home/sam/weewx/src/weectl.py', module='/home/sam/weewx/src/weewx/__init__.py')
    assert u.command(item(), here)[0] == '/usr/bin/python3 /home/sam/weewx/src/weectl.py extension install https://a.zip'
    assert u.command(item(name='WeeWX'), here)[0] is None


def test_another_weewx_conf_is_named():
    assert u.command(item(), there(config='/etc/weewx/weewx.conf'))[0].endswith('a.zip')
    assert u.command(item(), there(config='/etc/weewx/my two.conf'))[0].endswith("a.zip --config='/etc/weewx/my two.conf'")


@pytest.mark.parametrize('files, cgroup, want', [
    (SYSTEMD, None, 'sudo systemctl restart weewx'), (SYSTEMD[:1], None, None), ([], None, None),
    (SYSTEMD, '0::/system.slice/weewx.service\n', 'sudo systemctl restart weewx'),
    (SYSTEMD, '0::/system.slice/system-weewx.slice/weewx@two.service\n', 'sudo systemctl restart weewx@two'),
    (SYSTEMD, '0::/system.slice/cron.service\n', 'sudo systemctl restart weewx'),
    (['/etc/init.d/weewx'], None, 'sudo /etc/init.d/weewx stop\nsudo /etc/init.d/weewx start'),
    (['/.dockerenv'] + SYSTEMD, None, None)])
def test_how_to_restart(files, cgroup, want):
    here = there(*files, cgroup=cgroup)
    assert here['restart'] == want
    text = u.messages([item()], here=here)[0]
    assert (want in text) if want else ('afterwards.' in text and 'systemctl' not in text)


def test_a_container_wants_a_newer_image():
    here = there('/.dockerenv', module=PIP)
    assert u.command(item(name='WeeWX'), here)[0] is None and 'image' in u.command(item(name='WeeWX'), here)[1]
    assert 'container is made again' in u.messages([item()], here=here)[0]


def test_messages_are_escaped_and_split():
    one, = u.messages([item(used=False)])
    assert 'Upload &lt;data&gt;' in one and '(switched off)' in one and '<pre>' in one and one.startswith('<b>1 WeeWX update')
    many = u.messages([item(about='x' * 90)] * 30)
    assert len(many) > 1 and all(len(m) < 4096 for m in many)
    assert 'restart' not in u.messages([item(note='mine')])[0]


@pytest.fixture
def station(tmp_path):
    user = tmp_path / 'bin' / 'user'

    def ext(folder, text):
        (user / 'installer' / folder).mkdir(parents=True)
        (user / 'installer' / folder / 'install.py').write_text(text, encoding='utf-8')
    ext('windy', 'X(version="0.7", name="windy", files=[("bin/user", ["bin/user/windy.py"])])')
    ext('Rtcr', 'X(version="1", name="Rtcr", files=[("bin/user", ["bin/user/rtcr.py"])])')
    ext('Belchertown', 'X(version="1.3.1", name="Belchertown", files=[("skins/Belchertown", ["skins/Belchertown/skin.conf"])])')
    ext('mine', '# see https://github.com/me/mine.git\nX(version="1", name="mine")')
    (user / 'windy.py').write_text('VERSION = "0.7"')
    (user / 'rtcr.py').write_text('RTCR_VERSION = "0.3.7"')
    (user / 'owm.py').write_text('VERSION = "0.9"')
    (tmp_path / 'archive').mkdir()
    conf = {'WEEWX_ROOT': str(tmp_path), 'Watcher': {},
            'Engine': {'Services': {'restful_services': ['user.windy.Windy', 'user.owm.OWM'], 'report_services': 'user.rtcr.R'}},
            'StdReport': {'B': {'skin': 'Belchertown', 'enable': 'false'}}}
    return str(user), conf


def pages(windy='0.8'):
    return {GH + 'weewx/weewx/releases/latest': {'tag_name': 'v5.6.0'},
            RAW + 'matthewwall/weewx-windy/HEAD/install.py': b'X(version="%s")' % windy.encode(),
            RAW + 'matthewwall/weewx-owm/HEAD/install.py': b'X(version="0.9")',
            GH + 'poblabs/weewx-belchertown/releases/latest': {'tag_name': 'weewx-belchertown-3.2.3'},
            GH + 'me/mine/releases/latest': {'tag_name': '2'}}


def test_a_whole_station(station):
    user, conf = station
    lines = [l for l in u.report(u.Checker(conf, user, '5.6.0', web(pages())).look()) if not l.startswith('    ')]
    assert lines[0] == 'Update available: mine 1 -> 2  https://github.com/me/mine/releases/tag/2'
    assert lines[1].startswith('Update available: windy 0.7 -> 0.8')
    assert lines[2].startswith('Update available, but switched off here: Belchertown 1.3.1 -> 3.2.3')
    assert lines[3] == 'Up to date: WeeWX 5.6.0, owm 0.9'
    assert lines[4:] == ['Could not check: Rtcr 0.3.7, not known where it is published']


def test_an_extension_can_name_its_own_source_and_true_version(station):
    user, conf = station
    root = os.path.dirname(os.path.dirname(user))
    os.makedirs(os.path.join(root, 'skins', 'gtown'))
    with open(os.path.join(root, 'skins', 'gtown', 'skin.conf'), 'w') as f:
        f.write('# skin\nSKIN_VERSION = 0.10.51\n')
    os.makedirs(os.path.join(user, 'installer', 'gtown'))
    with open(os.path.join(user, 'installer', 'gtown', 'install.py'), 'w') as f:
        f.write('# https://github.com/other/thing\nUPDATE_SOURCE = "github:x/y"\nX(version="0.10.1", name="gtown")')
    i = {i['name']: i for i in u.installed(user, conf)}['gtown']
    assert (i['version'], i['source']) == ('0.10.51', 'github:x/y')
    conf['Watcher'] = {'extensions': {'gtown': 'github:mine/fork'}}
    assert {i['name']: i for i in u.installed(user, conf)}['gtown']['source'] == 'github:mine/fork'


def test_files_copied_in_by_hand_are_mentioned(station):
    user, conf = station
    for name in ('radiationhours', 'mine_helper', 'extensions', '__init__'):
        open(os.path.join(user, name + '.py'), 'w').close()
    lines = list(u.report(u.Checker(conf, user, '5.6.0', web(pages())).look()))
    assert lines[-1] == 'Copied in by hand, so not checked: radiationhours.py'
    conf['Watcher'] = {'extensions': {'radiationhours': 'github:x/r'}}
    assert not any(l.startswith('Copied') for l in u.report(u.Checker(conf, user, '5.6.0', web(pages())).look()))


@pytest.mark.parametrize('ignore', ['radiationhours', 'radiationhours.py', ['RadiationHours.py', 'other']])
def test_a_file_copied_in_by_hand_can_be_ignored(station, ignore):
    user, conf = station
    for name in ('radiationhours', 'alltime'):
        open(os.path.join(user, name + '.py'), 'w').close()
    conf['Watcher'] = {'ignore': ignore}
    assert [i['name'] for i in u.installed(user, conf) if i.get('loose')] == ['alltime.py']


def test_the_owner_can_add_a_source_and_ignore(station):
    user, conf = station
    conf['Watcher'] = {'ignore': ['Mine', 'windy'], 'extensions': {'rtcr': 'github:x/rtcr'}, 'notes': {'Rtcr': ['mine', 'be careful']}}
    got = {i['name']: i for i in u.installed(user, conf)}
    assert set(got) == {'Rtcr', 'Belchertown', 'owm'} and got['Rtcr']['source'] == 'github:x/rtcr'
    i = dict(got['Rtcr'], state=u.UPDATE, latest='1', page='p', why=None, archive='https://a.zip')
    assert 'mine, be careful' in list(u.report([i]))[1] and '⚠ update by hand: mine, be careful' in u.messages([i])[0]


def test_one_message_for_each_new_version(station, caplog):
    user, conf = station
    now, p = [1e9], pages()
    get = web(p)
    c = u.Checker(conf, user, '5.6.0', get, lambda: now[0])
    sent = lambda: [d for a, d in get.asked if 'sendMessage' in a]
    caplog.set_level(logging.INFO)
    c.save(c.telegram_file, {'token': 'SECRET', 'chat': 5})
    url = 'https://api.telegram.org/botSECRET/sendMessage'
    p[url] = OSError('failed at ' + url)
    assert c.due()
    c.run()
    assert len(sent()) == 1 and 'SECRET' not in caplog.text and 'message not sent' in caplog.text
    now[0] += u.DAY                          # it failed, so it is due tomorrow and tells again
    assert c.due()
    p[url] = {'ok': True, 'result': {}}
    c.run()
    assert b'windy' in sent()[1] and b'Belchertown' in sent()[1]
    now[0] += u.DAY
    assert not c.due()
    now[0] += 7 * u.DAY
    assert c.due()
    c.run()
    assert len(sent()) == 2                  # nothing new
    p[RAW + 'matthewwall/weewx-windy/HEAD/install.py'] = b'X(version="0.9")'
    c.run()
    assert b'0.9' in sent()[2] and b'mine' not in sent()[2]
    now[0] += 31 * u.DAY                     # one reminder, then quiet
    c.run()
    c.run()
    assert len(sent()) == 4 and b'Still+to+update' in sent()[3]


def test_no_network_is_not_up_to_date(station):
    user, conf = station
    now = [1e9]
    c = u.Checker(conf, user, '5.6.0', lambda *a: (_ for _ in ()).throw(OSError('down')), lambda: now[0])
    items = c.run()
    assert {i['state'] for i in items} == {u.UNKNOWN}
    now[0] += u.DAY
    assert c.due()


def test_weeks_of_silence_are_told_once(station):
    user, conf = station
    now, said = [1e9], []

    def get(url, data=None):
        if 'telegram' in url:
            said.append(data)
            return b'{"ok": true, "result": {}}'
        raise OSError('down')
    c = u.Checker(conf, user, '5.6.0', get, lambda: now[0])
    c.save(c.telegram_file, {'token': 'T', 'chat': 5})
    for days in (0, 10, 12, 1):
        now[0] += days * u.DAY
        c.run()
    assert len(said) == 1 and b'No+answer+for+three+weeks' in said[0]


# ---- errors -----------------------------------------------------------------

@pytest.fixture
def errors(tmp_path):
    (tmp_path / 'archive').mkdir()
    conf = {'WEEWX_ROOT': str(tmp_path), 'StdRESTful': {'Windy': {'api_key': 'hunter2hunter', 'station': 'X'}},
            'Watcher': {'errors': {'enable': 'true', 'after': '3', 'ignore': ['too many', 'user.quiet']}}}
    now, said = [1e9], []

    def get(url, data=None):
        if errors_down:
            raise OSError('down')
        said.append(urllib.parse.parse_qs(data.decode())['text'][0])
        return b'{"ok": true, "result": {}}'
    errors_down = []
    c = u.Checker(conf, str(tmp_path / 'bin' / 'user'), '5.6.0', get, lambda: now[0])
    c.save(c.telegram_file, {'token': 'T', 'chat': 5})
    h = u.Errors(c, lambda: now[0])
    h.now, h.said, h.down = now, said, errors_down
    root = logging.getLogger()
    root.addHandler(h)
    yield h
    root.removeHandler(h)


def test_only_an_error_that_keeps_happening_is_sent(errors):
    gt = logging.getLogger('user.gtown_json')
    gt.error("plugin 'flood' failed: HTTP Error 503")
    for n in range(3):
        errors.flush_due()
        assert not errors.said
        gt.error("plugin 'estofex' failed at %s: timed out", n)
        gt.warning('only a warning')
        errors.now[0] += 1800
    errors.flush_due()
    assert len(errors.said) == 1 and 'estofex' in errors.said[0] and '3 times' in errors.said[0]
    assert 'flood' not in errors.said[0] and 'warning' not in errors.said[0]
    for _ in range(60):                     # once a day while it goes on
        gt.error("plugin 'estofex' failed at 9: timed out")
        errors.now[0] += 1800
        errors.flush_due()
    assert len(errors.said) == 2 and '47 times' in errors.said[1]
    errors.now[0] += 2 * u.DAY
    errors.flush_due()
    assert len(errors.said) == 2 and not errors.seen


def test_a_restart_does_not_repeat_it(errors):
    log = logging.getLogger('user.a')
    for _ in range(3):
        log.error('no')
    errors.flush_due()
    again = u.Errors(errors.checker, errors.clock)
    for _ in range(3):
        again.emit(logging.LogRecord('user.a', logging.ERROR, '', 1, 'no', (), None))
    again.flush_due()
    assert len(errors.said) == 1


def test_a_crash_is_sent_at_once_with_its_reason(errors):
    log = logging.getLogger('__main__')
    log.critical('Caught unrecoverable exception:')
    for line in ("    ****  got an unexpected argument 'enable'", '    ****  Traceback:', '    ****  Exiting.'):
        log.critical(line)
    assert errors.wake.is_set()
    errors.flush_due()
    assert errors.said == ["<b>WeeWX stopped with an error</b>\n\n<b>WeeWX</b>\nCaught unrecoverable exception:\n"
                           "got an unexpected argument &#x27;enable&#x27;"]


def test_only_what_stopped_weewx_is_sent_on_exit(errors):
    for _ in range(3):
        logging.getLogger('user.a').error('no')
    errors.last_words()
    assert not errors.said
    logging.getLogger('__main__').critical('stop')
    errors.last_words()
    errors.last_words()
    assert len(errors.said) == 1 and 'stop' in errors.said[0]


def test_ignored_and_own_errors_are_not_sent(errors):
    for _ in range(5):
        logging.getLogger('weewx.restx').error('HTTP Error 429: TOO MANY REQUESTS')
        logging.getLogger('user.quiet').error('x')
        u.log.error('message not sent')
    assert not errors.seen


def test_when_telegram_is_down_it_waits_and_tries_again(errors):
    errors.down.append(1)
    logging.getLogger('__main__').critical('stop')
    errors.flush_due()
    errors.down.clear()
    errors.flush_due()
    assert not errors.said
    errors.now[0] += u.GAP + 1
    errors.flush_due()
    assert len(errors.said) == 1


def test_memory_and_message_stay_small(errors):
    for n in range(300):
        for _ in range(3):
            logging.getLogger('user.' + 'x' * n).error('<b>' + 'y' * 5000)
    assert len(errors.seen) <= 200
    errors.flush_due()
    assert len(errors.said) == 1 and len(errors.said[0]) < 4096 and 'more, see the WeeWX log' in errors.said[0]


@pytest.mark.parametrize('text', [
    'failed https://me:PRIVATE@x.org/PRIVATE?appid=PRIVATE&b=1', 'with url: /data/2.5?lat=PRIVATE&lon=PRIVATE (Caused',
    "{'passkey': 'PRIVATE'}", 'api_key=PRIVATE', 'Authorization: Bearer PRIVATE', 'token PRIVATE', 'at PRIVATE%21'])
def test_nothing_private_is_sent(text):
    secret = 'a1B2c3D4e5F6a7B8c9D0e1'
    got = u.clean(text.replace('PRIVATE', secret), {secret + '!'})
    assert secret not in got


def test_known_secrets_and_plain_errors():
    conf = {'A': {'B': {'password': 'swordfish', 'station': 'home'}}}
    assert u.clean('login swordfish refused', u.secrets(conf)) == 'login *** refused'
    for t in ("gtown-json: plugin 'river' failed: The read operation timed out", "KeyError: 'lightning_num'"):
        assert u.clean(t) == t


# ---- sensors ----------------------------------------------------------------

class Station:
    """Two days of records, then whatever a test adds."""

    def __init__(self, folder, **options):
        os.makedirs(os.path.join(folder, 'archive'), exist_ok=True)
        self.now, self.mono, self.said, self.up = 1.7e9, None, [], True
        self.db = sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE archive (dateTime INTEGER, `interval` INTEGER, outTemp, soilMoist1, windDir, dewpoint, odd)')
        self.c = u.Checker({'WEEWX_ROOT': str(folder), 'Watcher': {'sensors': options}}, os.path.join(str(folder), 'bin', 'user'), '5')
        self.c.send = lambda t: (self.said.extend(t), True)[1] if self.up else False
        self.restart()

    def restart(self):
        self.s = u.Sensors(self.c, self.archive, lambda: self.now, lambda: self.now if self.mono is None else self.mono)

    @contextlib.contextmanager
    def archive(self):
        yield [r[1] for r in self.db.execute('pragma table_info(archive)')], 'archive', \
            lambda sql, args=(): self.db.execute(sql, args).fetchall()

    def run(self, hours, look=True, outTemp=50.0, soilMoist1=40, windDir=None, dewpoint=None, odd=1):
        for _ in range(round(hours * 12)):
            self.now += 300
            self.db.execute('INSERT INTO archive VALUES (?,5,?,?,?,?,?)', (self.now, outTemp, soilMoist1, windDir, dewpoint, odd))
            if look:
                self.s.round()


def test_a_quiet_sensor_is_told_once_and_again_when_back(tmp_path):
    s = Station(tmp_path)
    s.run(48, dewpoint=1, windDir=9)
    assert s.s.watching == ['outTemp', 'soilMoist1'] and not s.said
    s.run(0.9, soilMoist1=None)
    assert not s.said
    s.run(5, soilMoist1=None)
    assert s.said == ['<b>Gone quiet</b>\nsoilMoist1: nothing for 1 hour, last reading 40']
    s.restart()
    s.run(24 * 9, soilMoist1=None)          # longer than it looks back
    assert len(s.said) == 1
    s.run(0.1)
    assert len(s.said) == 1                 # one stray reading
    s.run(1)
    assert s.said[1:] == ['<b>Back again</b>\nsoilMoist1, after 9 days']


def test_sensors_that_stop_together_share_a_message(tmp_path):
    s = Station(tmp_path, also='odd')
    s.run(48)
    s.run(2, outTemp=None, soilMoist1=None, odd=None)
    assert len(s.said) == 1 and all(n + ': nothing' in s.said[0] for n in ('outTemp', 'soilMoist1', 'odd'))


def test_the_whole_station(tmp_path):
    s = Station(tmp_path)
    s.run(48)
    for _ in range(180):                    # time passes without records
        s.now += 60
        s.s.round()
    assert s.said == ['<b>Gone quiet</b>\nThe whole station: no weather data for 1 hour']
    s.run(0.25, soilMoist1=None)            # one sensor is slower to return
    assert len(s.said) == 2 and s.said[1] == '<b>Back again</b>\nThe whole station, after 3 hours'


def test_a_stop_of_weewx_itself_is_not_a_quiet_station(tmp_path):
    s = Station(tmp_path)
    s.run(48)
    s.now += 6 * 3600
    s.restart()
    s.s.round()
    s.run(0.25, soilMoist1=None)
    assert not s.said


def test_what_is_not_watched(tmp_path):
    s = Station(tmp_path, ignore='outTemp')
    s.run(12)
    s.run(2, soilMoist1=None)               # not known for a day yet
    assert not s.said and s.s.watching == []
    s = Station(tmp_path)
    for _ in range(40):                     # reports only now and then
        s.run(0.1)
        s.run(1.4, soilMoist1=None)
    assert not s.said and s.s.watching == ['outTemp']


def test_one_sensor_can_have_longer_and_a_failed_message_is_tried_again(tmp_path):
    s = Station(tmp_path, minutes={'soilMoist1': '180'})
    s.run(48)
    s.run(2.8, soilMoist1=None)
    assert not s.said
    s.up = False
    s.run(0.5, soilMoist1=None)
    s.up = True
    s.run(0.5, soilMoist1=None)
    assert len(s.said) == 1


def test_an_empty_archive(tmp_path):
    s = Station(tmp_path)
    s.s.round()
    assert not s.said


# ---- versions that mislead ----------------------------------------------------

def test_a_test_version_counts_when_there_is_nothing_else():
    assert u.latest('github:a/b', web({RAW + 'a/b/HEAD/install.py': b'X(version="3.4.0b1")'}))['version'] == '3.4.0b1'


def test_an_author_who_forgot_to_raise_the_installers_number():
    p = web({GH + 'a/b/releases/latest': {'tag_name': 'v4.5'}, RAW + 'a/b/v4.5/install.py': b'X(version="4.4")'})
    states = {v: u.check([item(source='github:a/b', version=v)], p)[0] for v in ('4.4', '4.3', '4.5')}
    assert states['4.4']['state'] == u.UNKNOWN and 'still says 4.4' in states['4.4']['why'] and not states['4.4']['retry']
    assert states['4.3']['state'] == u.UPDATE and states['4.5']['state'] == u.CURRENT
    # read from the module itself, it can be trusted
    assert u.check([item(source='github:a/b', version='4.4', true=True)], p)[0]['state'] == u.UPDATE


def test_an_installer_that_gives_its_details_as_a_dictionary():
    text = 'VERSION = "3.4"\nc = {"name": "not this"}\nd = {"version": VERSION, "name": "Sub", "description": "About"}\nX(d)'
    assert u.read_source(text)[:2] == ('Sub', '3.4') and u.read_source(text)[3] == 'About'


def test_the_built_in_list_is_well_formed():
    assert all(k == k.lower() for k in u.KNOWN)
    assert all(s is None or re.fullmatch(r'github:[\w.-]+(/[\w.-]+)+|zip:https://\S+', s) for s, _ in u.KNOWN.values())


# ---- somebody else's text -----------------------------------------------------

@pytest.mark.parametrize('version', ['2' + '.1' * 3000, '2' * 5000, '2.0' + 'b' * 5000])
def test_a_huge_version_is_no_version(version):
    got = u.latest('github:a/b', web({RAW + 'a/b/HEAD/install.py': b'X(version="%s")' % version.encode()}))
    assert got['version'] is None or len(got['version']) <= 30


def test_a_version_carries_nothing_else():
    assert u.plain('2.0b.evil.com') == '2.0b' and u.plain('v2<a href="https://evil">') == '2'
    for v in ('3.4.0b1', '3.5.0-rc02a', '0.1.0a28', '2022.02.27', '1.2.0-rc03', '0.9b3'):
        assert u.plain('v' + v) == v


def test_huge_or_nested_code_is_not_read():
    for text in ('x = 1' + '+1' * 600_000, 'x = ' + '-' * 90_000 + '1', 'x = a' + '.b' * 90_000):
        try:
            assert u.read_source(text)[:2] == (None, None)
        except (RecursionError, MemoryError):
            pass                                # check() reports it as could not be reached


def test_a_download_cannot_lead_to_another_repository():
    url = 'https://github.com/a/b/releases/download/../../../../evil/r/archive/HEAD.zip'
    got = u.latest('github:a/b', web({GH + 'a/b/releases/latest': {'tag_name': 'v2', 'assets': [{'browser_download_url': url}]}}))
    assert 'evil' not in str(got)


# ---- found in review, 2026-12-28 ----------------------------------------------

def test_a_log_format_in_weewx_conf_is_no_obstacle():
    configobj = pytest.importorskip('configobj')
    conf = configobj.ConfigObj(['[Logging]', 'format = "%(asctime)s %(levelname)s"', '[X]', 'password = sword%(fish)s'])
    assert 'sword%(fish)s' in u.secrets(conf)


@pytest.mark.parametrize('conf, text', [
    ({'password': 'ab1cd'}, 'login failed with ab1cd'), ({'passphrase': 'open sesame'}, 'bad open sesame here'),
    ({'pass': 'xyzzy1'}, 'xyzzy1'), ({'password': ['one', 'two three']}, 'login one,two three refused'),
    ({}, "{'password': 'one two three'}"), ({}, 'ftp://u:one/two@host/x'), ({}, 'https://x.org/p?u=me@y.org&key=one')])
def test_no_part_of_a_password_is_sent(conf, text):
    got = u.clean(text, u.secrets(conf))
    assert not any(w in got for w in ('ab1cd', 'sesame', 'xyzzy1', 'one', 'two', 'three')), got


def test_a_short_password_does_not_spoil_other_words():
    assert u.clean('category cat', u.secrets({'password': 'cat'})) == 'category ***'


def test_many_long_errors_still_fit_in_a_message(errors):
    for n in range(12):
        for _ in range(3):
            logging.getLogger('user.' + 'abcdefghijkl'[n]).error('"<&>\' ' * 100)
            logging.getLogger('user.' + 'abcdefghijkl'[n]).error('    ****  ' + '"<&>\' ' * 100)
    errors.flush_due()
    assert len(errors.said) == 1 and len(errors.said[0]) < 4096 and 'more, see the WeeWX log' in errors.said[0]


def crash(*lines):
    logging.getLogger('__main__').critical(lines[0])
    for line in lines[1:]:
        logging.getLogger('__main__').critical('    ****  ' + line)


def test_a_second_crash_with_another_cause_is_told(errors):
    crash('Caught unrecoverable exception:', "KeyError: 'a'", 'Exiting.')
    errors.flush_due()
    errors.now[0] += 3600
    crash('Caught unrecoverable exception:', "KeyError: 'a'", 'Exiting.')
    errors.flush_due()
    assert len(errors.said) == 1
    crash('Caught unrecoverable exception:', 'TypeError: b', 'Exiting.')
    errors.flush_due()
    assert len(errors.said) == 2 and 'TypeError' in errors.said[1]


def test_stopped_is_only_said_when_it_stopped(errors):
    crash('Database OperationalError exception: locked', 'Waiting 2 minutes then retrying...')
    errors.flush_due()
    assert 'stopped' not in errors.said[0] and 'then retrying' in errors.said[0]
    crash('Keyboard interrupt.')
    errors.last_words()
    assert len(errors.said) == 1


def test_ignore_reads_the_lines_that_follow_too(errors):
    errors.ignore.append('connection refused')
    for _ in range(4):
        logging.getLogger('weewx.reportengine').error("Caught unrecoverable exception in generator 'X'")
        logging.getLogger('weewx.reportengine').error('        ****  [Errno 111] Connection refused')
        logging.getLogger('weewx.reportengine').error('        ****  Generator terminated')
    errors.flush_due()
    assert not errors.said and not errors.seen


def test_a_clock_put_right_is_not_a_quiet_station(tmp_path):
    s = Station(tmp_path)
    s.run(48)
    s.mono = s.now
    s.restart()
    s.s.round()
    s.now += 5 * 3600                       # the clock jumps, a minute passes
    s.mono += 60
    s.s.round()
    assert not s.said


def test_a_sensor_is_watched_as_soon_as_it_is_back(tmp_path):
    s = Station(tmp_path)
    s.run(24 * 7)
    s.run(24 * 5, soilMoist1=None)
    s.run(3)
    assert len(s.said) == 2
    s.restart()
    s.run(2, soilMoist1=None)
    assert len(s.said) == 3 and 'soilMoist1: nothing' in s.said[2]


@pytest.mark.parametrize('new, old, want', [
    ('0.1.0a28', '0.1.0a27', True), ('0.1.0a27', '0.1.0a28', False), ('0.9b3', '0.9b2', True), ('1.0b1', '1.0a9', True),
    ('1.0rc1', '1.0b9', True), ('1.0-rc02a', '1.0-rc02a', False), ('1.0a10', '1.0a9', True),
    ('2.1.0', '2.02', True), ('2.0.3', '2.02', True), ('0.10', '0.09', True), ('1.00', '1.0', False)])
def test_order_of_test_versions_and_leading_zeros(new, old, want):
    assert u.is_newer(new, old) is want


def test_an_installer_number_higher_than_every_release():
    p = web({TAGS: refs('v0.4.1', 'v0.3'), RAW + 'a/b/HEAD/install.py': b'X(version="0.31")', RAW + 'a/b/v0.4.1/install.py': b'X(version="0.31")'})
    got, = u.check([item(source='github:a/b', version='0.31')], p)
    assert got['state'] == u.UNKNOWN and '0.4.1 is out' in got['why']


# ---- ways to send ------------------------------------------------------------

UPDATE = ['<b>1 WeeWX update available</b>\n\n<b>a_b</b> 1 → 2 &lt;x&gt;\n<a href="https://e.org/?a=1&amp;b=2">Project page</a>\n<pre>run a_b</pre>']


def sender(tmp_path, down=(), answer=b'{"id": "1", "ok": true, "result": {}}'):
    os.makedirs(str(tmp_path / 'archive'), exist_ok=True)
    c = u.Checker({'WEEWX_ROOT': str(tmp_path)}, str(tmp_path / 'user'), '5.6.0', clock=lambda: c.now)
    c.now, c.sent, c.down = 1e9, [], set(down)

    def get(url, data=None, headers=None):
        if any(d in url for d in c.down):
            raise urllib.error.HTTPError(url, 500, 'SECRET', {}, None)
        c.sent.append((url, data, headers))
        return answer
    c.get = get
    c.save(c.way_file('ntfy'), {'server': 'https://ntfy.example', 'topic': 'T', 'token': 'K'})
    c.save(c.way_file('discord'), {'url': 'https://discord.example/SECRET'})
    return c


def test_each_way_gets_its_own_format(tmp_path):
    c = sender(tmp_path)
    c.save(c.way_file('webhook'), {'url': 'http://ha.example/hook'})
    assert c.send(UPDATE) is True
    got = {url.split('/')[2]: (json.loads(data), headers) for url, data, headers in c.sent}
    body = 'a_b 1 → 2 <x>\nProject page: https://e.org/?a=1&b=2\nrun a_b'
    assert got['ntfy.example'][0] == {'topic': 'T', 'title': '1 WeeWX update available', 'message': body}
    assert got['ntfy.example'][1]['Authorization'] == 'Bearer K'
    assert got['ha.example'][0] == {'title': '1 WeeWX update available', 'message': body}
    assert got['discord.example'][0] == {'allowed_mentions': {'parse': []}, 'content':
        '**1 WeeWX update available**\n\n**a\\_b** 1 → 2 \\<x>\n[Project page](<https://e.org/?a=1&b=2>)\n```\nrun a_b\n```'}


def test_only_the_way_that_failed_is_tried_again(tmp_path, caplog):
    c = sender(tmp_path, down=['discord'])
    assert c.send(UPDATE) is True and len(c.sent) == 1
    assert 'discord: HTTPError 500' in caplog.text and 'SECRET' not in caplog.text
    c.resend()
    assert len(c.sent) == 1 and c.load(c.unsent_file)
    c.down.clear()
    c.resend()
    assert [url for url, *_ in c.sent][1:] == ['https://discord.example/SECRET'] and not c.load(c.unsent_file)
    c.resend()
    assert len(c.sent) == 2


def test_what_waits_is_given_up_in_the_end(tmp_path):
    c = sender(tmp_path, down=['discord'])
    for _ in range(30):
        c.send(UPDATE)
    assert len(c.load(c.unsent_file)['discord']) == 20
    c.down.clear()
    c.sent.clear()
    c.now += 4 * u.DAY
    c.resend()
    assert not c.sent and not c.load(c.unsent_file)


def test_when_every_way_fails_the_caller_tries_again(tmp_path):
    c = sender(tmp_path, down=['ntfy', 'discord'])
    assert c.send(UPDATE) is False and not c.load(c.unsent_file)


def test_a_web_page_is_not_an_ntfy_server(tmp_path):
    c = sender(tmp_path, answer=b'<html>')
    assert not c.deliver('ntfy', c.ways()['ntfy'], UPDATE)


@pytest.mark.parametrize('text', ['\n\n'.join(['é→' * 300] * 20), '\n'.join(['é→' * 30] * 300), 'é→' * 9000], ids=['paragraphs', 'lines', 'one line'])
def test_pieces_fit_and_lose_nothing(text):
    def size(t):
        return len(t.encode())
    out = u.pieces([text], str, 3800, size)
    assert all(0 < size(t) <= 3800 for t in out)
    assert ''.join(''.join(out).split()) == ''.join(text.split())


class Mail:
    tls, log = True, None

    def __init__(self, *a, **k):
        Mail.log = [a]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def ehlo(self):
        pass

    def has_extn(self, _):
        return Mail.tls

    def starttls(self, context):
        assert context.check_hostname
        Mail.log.append('tls')

    def login(self, *a):
        Mail.log.append(a)

    def send_message(self, m):
        Mail.log.append(m)


def test_email(monkeypatch):
    monkeypatch.setattr(u.smtplib, 'SMTP', Mail)
    conf = {'host': 'mail.example', 'port': '587', 'user': 'me', 'password': 'P', 'from': 'a@e.org', 'to': 'b@e.org, c@e.org'}
    Mail.tls = True
    u.send_email(conf, UPDATE)
    assert Mail.log[:3] == [('mail.example', 587), 'tls', ('me', 'P')]
    m = Mail.log[3]
    assert m['Subject'] == '1 WeeWX update available' and m['To'] == 'b@e.org, c@e.org' and 'run a_b' in m.get_content()
    Mail.tls = False
    with pytest.raises(RuntimeError):       # never a password without encryption
        u.send_email(conf, UPDATE)
    assert len(Mail.log) == 1


def test_a_redirect_is_not_a_delivery():
    import http.server
    import threading

    class Moved(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            self.send_response(301)
            self.send_header('Location', '/elsewhere')
            self.end_headers()

        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass
    s = http.server.HTTPServer(('127.0.0.1', 0), Moved)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        with pytest.raises(urllib.error.HTTPError):
            u.send_webhook({'url': 'http://127.0.0.1:%d/' % s.server_port}, UPDATE, u.fetch)
    finally:
        s.shutdown()


def github(answers):
    """A pretend GitHub that notes the token it was asked with."""
    def get(url, data=None, headers=None):
        token = (headers or {}).get('Authorization')
        get.asked.append((url, token))
        code = answers.get(token, 200)
        if code != 200:
            raise urllib.error.HTTPError(url, code, 'no', {}, None)
        return b'{"resources": {"core": {"limit": 5000}}}'
    get.asked = []
    return get


def test_the_token_goes_to_the_api_only():
    web = github({})
    get = u.with_token('abc', web)
    get(GH + 'a/b/releases/latest'), get(RAW + 'a/b/HEAD/install.py'), get(TAGS), get('https://api.github.com.example.org/')
    assert [t for _, t in web.asked] == ['Bearer abc', None, None, None]


@pytest.mark.parametrize('code, tries', [(401, 1), (403, 2)])
def test_it_goes_on_without_a_refused_token(code, tries, caplog):
    web = github({'Bearer old': code})
    get = u.with_token('old', web)
    assert get(GH + 'a/b') and get(GH + 'c/d')
    assert [t for _, t in web.asked].count('Bearer old') == tries and [t for _, t in web.asked].count(None) == 2
    assert caplog.text.count('refused the token') == (code == 401) and 'old' not in caplog.text


def test_a_missing_page_is_not_asked_for_twice():
    web = github({'Bearer abc': 404})
    assert u._maybe(u.with_token('abc', web), GH + 'a/b') is None and len(web.asked) == 1


@pytest.mark.parametrize('to, kept', [('https://api.github.com/repositories/1', True), ('https://example.org/', False),
                                      ('http://api.github.com/x', False)])
def test_a_redirect_keeps_the_token_within_the_api(to, kept):
    req = urllib.request.Request(GH + 'a/b', headers={'Authorization': 'Bearer abc'})
    assert u.KeepToken().redirect_request(req, None, 301, 'moved', {}, to).has_header('Authorization') is kept


def test_setup_github(station, monkeypatch, capsys):
    user, conf = station
    web = github({'Bearer bad': 401})
    c = u.Checker(conf, user, '5.6.0', web)
    for wrong in 'bad', '', 'two words':
        monkeypatch.setattr(u.getpass, 'getpass', lambda _: wrong)
        assert u.setup(c, 'github') == 1 and not os.path.exists(c.way_file('github'))
    monkeypatch.setattr(u.getpass, 'getpass', lambda _: ' good ')
    assert u.setup(c, 'github') == 0 and '5000' in capsys.readouterr().out
    assert c.load(c.way_file('github')) == {'token': 'good'} and not c.ways()       # not a way to get messages
    if os.name == 'posix':
        assert os.stat(c.way_file('github')).st_mode & 0o777 == 0o600
    del web.asked[:]
    c.look()
    assert ('https://api.github.com/repos/weewx/weewx/releases/latest', 'Bearer good') in web.asked


def test_setup_saves_only_what_works(tmp_path, monkeypatch, capsys):
    c = sender(tmp_path, down=['bad'])
    monkeypatch.setattr(u.getpass, 'getpass', lambda _: 'https://bad.example/SECRET')
    assert u.setup(c, 'webhook') == 1 and 'webhook' not in c.ways()
    assert 'SECRET' not in capsys.readouterr().out
    monkeypatch.setattr(u.getpass, 'getpass', lambda _: 'https://good.example/x')
    assert u.setup(c, 'webhook') == 0 and c.ways()['webhook'] == {'url': 'https://good.example/x'}
    assert u.test(c) == 0


@pytest.mark.parametrize('setting, day, reminded', [
    (None, 29, False), (None, 31, True), ('10', 9, False), ('10', 11, True), ('0', 400, False), ('soon', 29, False), ('soon', 31, True)])
def test_when_to_remind(tmp_path, monkeypatch, setting, day, reminded):
    os.makedirs(str(tmp_path / 'archive'))
    now, sent = [1e9], []
    config = {'WEEWX_ROOT': str(tmp_path), 'Watcher': {} if setting is None else {'remind_days': setting}}
    c = u.Checker(config, str(tmp_path / 'user'), '5.6.0', clock=lambda: now[0])
    monkeypatch.setattr(c, 'look', lambda: [item(state=u.UPDATE, retry=False)])
    monkeypatch.setattr(c, 'send', lambda texts: sent.append(texts[0]) or True)
    c.run()
    now[0] += day * u.DAY
    c.run()
    c.run()                                 # and only once
    assert len(sent) == 1 + reminded and ('Still to update' in sent[-1]) == reminded


def test_watcher_checks_itself_once_it_says_where_it_is_published(station):
    user, conf = station
    os.makedirs(os.path.join(user, 'installer', 'watcher'))
    path = os.path.join(user, 'installer', 'watcher', 'install.py')
    for line, source in ('', None), ('UPDATE_SOURCE = "github:a/b"', 'github:a/b'):
        with open(path, 'w') as f:
            f.write(line + '\nX(version="0.5.0", name="watcher")')
        found = {i['name']: i for i in u.installed(user, conf)}
        assert (found['watcher']['source'] if source else found.get('watcher')) == source


def test_setup_before_weewx_has_ever_run(tmp_path):
    c = u.Checker({'WEEWX_ROOT': str(tmp_path)}, str(tmp_path / 'user'), '5.6.0')
    c.save(c.way_file('ntfy'), {'topic': 'T'})
    assert c.ways() == {'ntfy': {'topic': 'T'}}


# ---- release notes -----------------------------------------------------------

@pytest.mark.parametrize('notes, want', [
    ("## What's Changed\r\n* Norwegian by @a in https://github.com/x/y/pull/1\r\n\r\n## New Contributors\r\n* @a made it\r\n\r\n"
     "**Full Changelog**: https://github.com/x/y/compare/1...2", '- Norwegian'),
    ('# weewx-x 4.2\n\n**Two fixes,\nand more.**  See [the page](https://e.org).', 'Two fixes, and more. See the page.'),
    ('Fixes:\n- one\n  goes on\n- [x-1.zip](https://e.org)\n```\nrm -rf /\n```\n1. two', '- one goes on\n- two'),
    ('```weectl x```\n- Fixed a bug', '- Fixed a bug'), ('* [Fix crash](https://g/1)\n* [#12](https://g/2)', '- Fix crash'),
    ('## Installer fixes\n- keeps config\n## Installation\n- unzip it', '- keeps config'), ('## Thanks to Bob, rain works\n- fix a\n## Thanks\n- Bob', '- fix a'),
    ('## Distributions\n* [a](https://e.org) or b\n## Changes\nInitial release', 'Initial release'), ('Do it:\n```\nnever closed', ''), ('<img src="x">\n<!-- hidden -->\u202eodd\x07', 'odd'), (None, ''), ('', '')])
def test_gist(notes, want):
    assert u.gist(notes) == want


def test_gist_stays_short():
    for notes in ('word ' * 5000, '- point number one\n' * 500, 'x' * 9000):
        assert len(u.gist(notes)) < 300 and u.gist(notes).endswith('…') and '\n\n' not in u.gist(notes)


def release(tag, body='', **over):
    return dict({'tag_name': tag, 'body': body}, **over)


def test_security_in_a_version_that_was_skipped():
    get = web({GH + 'me/x/releases/latest': release('v1.3'), RAW + 'me/x/v1.3/install.py': b'X(version="1.3")',
               GH + 'me/x/releases?per_page=100&page=1': [
                   release('v1.4b1', 'security', prerelease=True), release('v1.3', '- Faster <b>maps</b>'),
                   release('v1.2', 'Fixes CVE-2026-1234'), release('v1.1', 'old security news')]})
    i, = u.check([item(name='x', version='1.1', source='github:me/x')], get)
    assert i['gist'] == '- Faster maps' and i['security'] == ['1.2']
    assert any('mention security (1.2)' in line for line in u.report([i]))
    one, = u.messages([item(name='plain'), i])
    assert one.index('<b>x</b>') < one.index('<b>plain</b>') and 'mention security (1.2)' in one and 'Not every author' not in one


def test_without_notes_the_update_is_still_told():
    get = web({GH + 'me/x/releases/latest': release('v1.3'), RAW + 'me/x/v1.3/install.py': b'X(version="1.3")',
               GH + 'me/x/releases?per_page=100&page=1': OSError('down')})
    i, = u.check([item(name='x', version='1.1', source='github:me/x')], get)
    assert i['state'] == u.UPDATE and i['unread'] and 'could not be read' in u.messages([i])[0]
    assert any('could not be read' in line for line in u.report([i]))


def test_no_extra_question_when_up_to_date():
    get = web({GH + 'me/x/releases/latest': release('v1.3'), RAW + 'me/x/v1.3/install.py': b'X(version="1.3")'})
    u.check([item(name='x', version='1.3', source='github:me/x')], get)
    assert not any('per_page' in a for a, _ in get.asked)


def test_notes_cannot_break_a_message():
    one, = u.messages([item(gist='</pre><b>& "x"', security=[])])
    assert '&lt;/pre&gt;&lt;b&gt;&amp;' in one


NOTES = GH + 'me/x/releases?per_page=100&page=%d'
X = {GH + 'me/x/releases/latest': release('v1.3'), RAW + 'me/x/v1.3/install.py': b'X(version="1.3")'}


def test_security_before_a_version_that_is_only_a_tag():
    get = web(dict(X, **{GH + 'me/x/releases/latest': release('v1.2'), NOTES % 1: [release('v1.2', 'Fixes CVE-2026-1')],
                         'https://github.com/me/x.git/info/refs?service=git-upload-pack': b'a refs/tags/v1.2\nb refs/tags/v1.3\n'}))
    i, = u.check([item(name='x', version='1.1', source='github:me/x')], get)
    assert i['latest'] == '1.3' and i['security'] == ['1.2'] and not i['gist']


def test_security_a_long_way_back():
    many = [release('v1.3')] + [release('v1.2.%d' % n) for n in range(150, 0, -1)] + [release('v1.1', 'a security fix'), release('v1.0', 'security')]
    get = web(dict(X, **{NOTES % 1: many[:100], NOTES % 2: many[100:]}))
    i, = u.check([item(name='x', version='1.0', source='github:me/x')], get)
    assert i['security'] == ['1.1']
    get = web(dict(X, **{NOTES % 1: many[:100]}))
    u.check([item(name='x', version='1.2.140', source='github:me/x')], get)
    assert not any('page=2' in a for a, _ in get.asked)          # and no further than needed


@pytest.mark.parametrize('text, want', [
    ('a remote code execution bug', True), ('denial of service', True), ('SQL-injection', True), ('path-traversal', True), ('__Security fix__', True),
    ('insecure default', True), ('GHSA-abcd-1234', True), ('XSS', True), ('secure8 force', False), ('source code', False), ('logs without having to use any privilege escalation', False), ('a cross on the map', False)])
def test_words_for_security(text, want):
    assert bool(u.SECURITY.search(text)) == want


@pytest.mark.parametrize('body, again', [('Fixes CVE-2026-1', True), ('Faster', False)])
def test_notes_that_could_not_be_read_are_looked_at_again(tmp_path, monkeypatch, body, again):
    os.makedirs(str(tmp_path / 'archive'))
    now, sent, works = [1e9], [], [True]
    p = dict(X, **{NOTES % 1: urllib.error.HTTPError('x', 403, 'limit', {}, None)})
    c = u.Checker({'WEEWX_ROOT': str(tmp_path)}, str(tmp_path / 'user'), '5.6.0', web(p), lambda: now[0])
    monkeypatch.setattr(c, 'look', lambda: u.check([item(name='x', version='1.1', source='github:me/x')], c.get))
    monkeypatch.setattr(c, 'send', lambda texts: works[0] and (sent.append(texts[0]) or True))
    c.run()
    assert len(sent) == 1 and 'could not be read' in sent[0]
    now[0] += u.DAY
    assert c.due()
    p[NOTES % 1] = [release('v1.3', body)]
    works[0] = False                        # this message fails, so it is sent the day after
    c.run()
    works[0] = True
    now[0] += u.DAY
    if again:
        assert c.due()
    c.run()
    c.run()
    assert len(sent) == 1 + again and (not again or 'Security mentioned' in sent[1] and 'mention security (1.3)' in sent[1])
    now[0] += u.DAY
    assert not c.due()


def test_unreadable_notes_do_not_mean_daily_checks_for_ever(tmp_path, monkeypatch):
    os.makedirs(str(tmp_path / 'archive'))
    now = [1e9]
    c = u.Checker({'WEEWX_ROOT': str(tmp_path)}, str(tmp_path / 'user'), '5.6.0', web(dict(X, **{NOTES % 1: b'<html>'})), lambda: now[0])
    monkeypatch.setattr(c, 'look', lambda: u.check([item(name='x', version='1.1', source='github:me/x')], c.get))
    monkeypatch.setattr(c, 'send', lambda texts: True)
    c.run()
    now[0] += 8 * u.DAY
    c.run()
    now[0] += 2 * u.DAY
    assert not c.due()


def test_pip_always_names_weewx_conf():
    conf = os.path.expanduser('~/weewx-data/weewx.conf')
    here = there('/home/sam/my env/bin/weectl', module=PIP, python='/home/sam/my env/bin/python3', config=conf)
    assert '--config=' in u.command(item(), here)[0]
