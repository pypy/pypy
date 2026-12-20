#!/usr/bin/env python3

"""
Verify the versions.json file that describes the valid downloads.
- all the files should be valid
- the other fields should have valid values
- the pypy_version should be in the repo tags

By default will download https://buildbot.pypy.org/pypy/versions.json parse it, and
check against the files in https://downloads.python.org/pypy/
Can be run as check_versions.py <filename>, in which case it will check the files in
https://buildbot.pypy.org/mirror/
"""

import argparse
import hashlib
import json
import re
from urllib import request, error
import sys
import time


def assert_equal(a, b):
    if a != b:
        raise ValueError(f"'{a}' != '{b}'")


def assert_different(a, b):
    if a == b:
        raise ValueError(f"'{a}' == '{b}'")


def assert_in(a, b):
    if a not in b:
        raise ValueError(f"'{a}' not in '{b}'")


# A checksums entry is a '<sha256>  <filename>' pair. Match those directly so
# the same parser works on both the reStructuredText source and the rendered
# HTML at https://pypy.org/checksums, where each block's first line is glued to
# the surrounding <pre> markup and would not survive a naive line.split().
_CHECKSUM_RE = re.compile(r'([0-9a-fA-F]{64})[ \t]+(pypy[^\s<]+)')


def parse_checksums(text):
    """Parse a checksums document into {filename: sha256}.

    Works on both the checksums.rst source and the rendered HTML page, since we
    extract every '<sha256>  <filename>' pair and ignore any surrounding markup.
    """
    checksums = {}
    for digest, filename in _CHECKSUM_RE.findall(text):
        checksums[filename] = digest.lower()
    return checksums


def released_recently(d, now=None, maxage_days=31):
    """True if release entry d has a 'date' within maxage_days of now."""
    date = d.get('date')
    if not date:
        return False
    try:
        released = time.mktime(time.strptime(date, "%Y-%m-%d"))
    except ValueError:
        return False
    if now is None:
        now = time.time()
    ret = 0 <= (now - released) <= maxage_days * 24 * 60 * 60
    if not ret:
        print(f"\nnot checking checksum, {date} is over {maxage_days} days ago")
    return ret


def load_checksums(source):
    """Load checksums from a local path or an http(s) URL, or None if not given."""
    if source is None:
        return None
    if source.startswith('http://') or source.startswith('https://'):
        text = request.urlopen(source).read().decode('utf-8')
    else:
        with open(source) as fid:
            text = fid.read()
    checksums = parse_checksums(text)
    if not checksums:
        raise ValueError(f"no sha256 checksums found in '{source}'")
    return checksums


pypy_versions = {
                 '8.1.1': {'python_version': ['3.12.15', '2.7.18'],
                           'date': '2026-12-03',
                          },
                 '8.0.1': {'python_version': ['3.12.15', '3.11.17', '2.7.18'],
                           'date': '2026-10-14',
                          },
                 '8.0.0': {'python_version': ['3.12.14', '3.11.16', '2.7.18'],
                           'date': '2026-09-19',
                          },
                 '7.3.23': {'python_version': ['3.11.15', '2.7.18'],
                           'date': '2026-05-26',
                          },
                 '7.3.22': {'python_version': ['3.11.15', '2.7.18'],
                           'date': '2026-04-28',
                          },
                 '7.3.21': {'python_version': ['3.11.15', '2.7.18'],
                           'date': '2026-03-13',
                          },
                 '7.3.20': {'python_version': ['3.11.13', '2.7.18'],
                           'date': '2025-07-04',
                          },
                 '7.3.19': {'python_version': ['3.11.11', '3.10.16', '2.7.18'],
                           'date': '2025-02-26',
                          },
                 '7.3.18': {'python_version': ['3.11.11', '3.10.16', '2.7.18'],
                           'date': '2025-02-06',
                          },
                 '7.3.17': {'python_version': ['3.10.14', '2.7.18'],
                           'date': '2024-08-28',
                          },
                 '7.3.16': {'python_version': ['3.10.14', '3.9.19', '2.7.18'],
                           'date': '2024-04-24',
                          },
                 '7.3.15': {'python_version': ['3.10.13', '3.9.18', '2.7.18'],
                           'date': '2024-01-15',
                          },
                 '7.3.14': {'python_version': ['3.10.13', '3.9.18', '2.7.18'],
                           'date': '2023-12-25',
                          },
                 '7.3.13': {'python_version': ['3.10.13', '3.9.18', '2.7.18'],
                           'date': '2023-09-29',
                          },
                 '7.3.12': {'python_version': ['3.10.12', '3.9.17', '2.7.18'],
                           'date': '2023-06-16',
                          },
                 '7.3.12rc2': {'python_version': ['3.10.11', '3.9.16', '2.7.18'],
                           'date': '2023-05-28',
                          },
                 '7.3.12rc1': {'python_version': ['3.10.9', '3.9.16', '2.7.18'],
                           'date': '2023-05-13',
                          },
                 '7.3.11': {'python_version': ['3.9.16', '3.8.16', '2.7.18'],
                           'date': '2022-12-29',
                          },
                 '7.3.10': {'python_version': ['3.9.15', '3.8.15', '2.7.18'],
                           'date': '2022-12-06',
                          },
                 '7.3.10rc3': {'python_version': ['3.9.15', '3.8.15', '2.7.18'],
                           'date': '2022-11-24',
                          },
                 '7.3.9': {'python_version': ['3.9.12', '3.8.13', '3.7.13', '2.7.18'],
                           'date': '2022-03-30',
                          },
                 '7.3.8': {'python_version': ['3.9.10', '3.8.12', '3.7.12', '2.7.18'],
                           'date': '2022-02-19',
                          },
                 '7.3.8rc2': {'python_version': ['3.9.10', '3.8.12', '3.7.12', '2.7.18'],
                           'date': '2022-02-11',
                          },
                 '7.3.8rc1': {'python_version': ['3.9.10', '3.8.12', '3.7.12', '2.7.18'],
                           'date': '2022-01-26',
                          },
                 '7.3.7': {'python_version': ['3.8.12', '3.7.12'],
                           'date': '2021-10-25',
                          },
                 '7.3.6': {'python_version': ['3.8.12', '3.7.12', '2.7.18'],
                           'date': '2021-10-17',
                          },
                 '7.3.6rc3': {'python_version': ['3.8.12', '3.7.12', '2.7.18'],
                           'date': '2021-10-12',
                          },
                 '7.3.6rc2': {'python_version': ['3.8.12', '3.7.12', '2.7.18'],
                           'date': '2021-10-06',
                          },
                 '7.3.6rc1': {'python_version': ['3.8.12', '3.7.12', '2.7.18'],
                           'date': '2021-09-13',
                          },
                 '7.3.5': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-05-23',
                          },
                 '7.3.5rc3': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-05-19',
                          },
                 '7.3.5rc2': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-05-05',
                          },
                 '7.3.5rc1': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-05-02',
                          },
                 '7.3.4': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-04-08',
                          },
                 '7.3.4rc2': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-04-04',
                          },
                 '7.3.4rc1': {'python_version': ['3.7.10', '2.7.18'],
                           'date': '2021-03-19',
                          },
                 '7.3.3': {'python_version': ['3.7.9', '3.6.12', '2.7.18'],
                           'date': '2020-11-21',
                          },
                 '7.3.3rc1': {'python_version': ['3.6.12'],
                           'date': '2020-11-11',
                          },
                 '7.3.2': {'python_version': ['3.7.9', '3.6.9', '2.7.13'],
                           'date': '2020-09-25',
                          },
                'nightly': {'python_version': ['2.7', '3.6', '3.7', '3.8', '3.9', '3.10', '3.11', '3.12']},
                }


def create_latest_versions(v):
    """Create a dictionary with key of cpython_version and value of the latest
    pypy version for that cpython"""
    ret = {}
    for pypy_ver, vv in v.items():
        if 'rc' in pypy_ver:
            # skip release candidates
            continue
        for pv in vv['python_version']:
            # for nightlies, we rely on python_version being major.minor while
            # for releases python_version is major.minor.patch
            if pv not in ret or (
                    vv['date'] > v[ret[pv]]['date']):
                ret[pv] = pypy_ver
    return ret


latest_pypys = create_latest_versions(pypy_versions)

# arches = ['aarch64', 'i686', 'x64', 'x86', 'darwin', 's390x', 'arm64']
arches = ['aarch64', 'i686', 'x64', 'x86', 'darwin', 'arm64']
platforms = ['linux', 'win32', 'win64', 'darwin']
arch_map={('aarch64', 'linux'): 'aarch64',
          ('i686', 'linux'): 'linux32',
          ('x64', 'linux'): 'linux64',
          ('s390x', 'linux'): 's390x',
          ('x86', 'win32'): 'win32',
          ('x64', 'win64'): 'win64',
          ('x64', 'darwin'): ['macos_x86_64', 'osx64'],
          ('arm64', 'darwin'): ['macos_arm64'],
         }

def check_tags(data):
    # Make sure the top tag appears in https://github/pypy/pypy
    # If this fails, probably forgot to do "git push --tags"
    URL_BASE = "https://github.com/pypy/pypy/releases/tag"
    pypy_newest_version = data[0]['pypy_version']
    for d in data:
        if d['pypy_version'] != pypy_newest_version:
            continue
        py_major, py_minor, py_patch = d['python_version'].split('.')
        tag = f"release-pypy{py_major}.{py_minor}-v{pypy_newest_version}"
        tag_url = f"{URL_BASE}/{tag}"
        try:
            r = request.urlopen(tag_url)
        except error.HTTPError as e:
            raise ValueError(f"could not find {tag}' on github. Does the tag exist (forgotten git push --tags)?") from None
        assert_equal(r.getcode(), 200)

def check_versions(data, url, verbose=0, check_times=True, nightly_only=False,
                   checksums=None, maxage_days=31):
    
    for d in data:
        if verbose > 0:
            print(f"checking {d['python_version']} {d['pypy_version']}")
        assert_in(d['pypy_version'], pypy_versions)
        v = pypy_versions[d['pypy_version']]
        assert_in(d['python_version'], v['python_version'])
        if ('rc' in d['pypy_version'] or 'nightly' in d['pypy_version']):
            assert d['stable'] is False
        else:
            assert d['stable'] is True
        if d['pypy_version'] == 'nightly':
            assert d['latest_pypy'] is False
        elif d['latest_pypy'] is True:
            assert_equal(latest_pypys[d['python_version']], d['pypy_version'])
        else:
            try:
                # Make sure there is only one latest version
                assert_different(latest_pypys[d['python_version']], d['pypy_version'])
            except KeyError:
                assert 'rc' in d['pypy_version']
        if 'date' in d:
            assert_equal(d['date'], v['date'])
        for f in d['files']:
            download_url = f['download_url']
            if verbose > 0:
                print(f'     checking {download_url:<80}', end='')
            if 'rc' not in d['pypy_version']:
                assert_in(f['filename'], download_url)
                assert_in(d['pypy_version'], download_url)
            if f['arch'] not in ('s390x',):
                # We dropped s390x uploads, don't bother checking historically
                assert_in(f['arch'], arches)
                assert_in(f['platform'], platforms)
                arch_plat = arch_map[(f['arch'], f['platform'])]
                py_ver = '.'.join(d['python_version'].split('.')[:2])
                if d['pypy_version'] == 'nightly':
                    if f['platform'] == "darwin":
                        if arch_plat[0] not in download_url and arch_plat[1] not in download_url:
                            raise ValueError(f"{arch_plat} not in {download_url}")
                    elif arch_plat == 'linux32':
                        # the nightly builds have a quirk in the linux32 file name
                        arch_plat = 'linux'
                        assert_in(arch_plat, download_url)
                    else:
                        assert_in(arch_plat, download_url)
                    py_ver_tuple = [int(s) for s in py_ver.split('.')]
                    if py_ver == "2.7":
                        py_ver = "main"
                elif f['platform'] == "darwin":
                    if arch_plat[0] not in download_url and arch_plat[1] not in download_url:
                        raise ValueError(f"{arch_plat} not in {download_url}")
                else:
                    assert_in(arch_plat, download_url)
                assert_in(py_ver, download_url)
            if d['pypy_version'] != 'nightly' and nightly_only:
                if verbose > 0:
                    print(f' ok')
                continue
            if url and not d['pypy_version'] == "nightly":
                download_url = '/'.join((url, download_url.rsplit('/', 1)[1]))
            try:
                r = request.urlopen(download_url)
            except error.HTTPError as e:
                raise ValueError(f"could not open '{download_url}', got {e}") from None
            assert_equal(r.getcode(), 200)
            if d['pypy_version'] == 'nightly' and (py_ver_tuple > [3, 10] or py_ver == "main"):
                print('time-check', end='')
                # nightly builds do not have a date entry, use time.time()
                target = time.strftime("%Y-%m-%d")
                # Check that the last modified time is within a week of target
                # The modified time is something like  Mon, 06 Jun 2022 05:41:46
                modified_time_str = ' '.join(r.getheader("Last-Modified").split(' ')[1:4])
                expected_time = time.mktime(time.strptime(target, "%Y-%m-%d"))
                modified_time = time.mktime(time.strptime(modified_time_str, "%d %b %Y"))
                delta_days = abs(expected_time - modified_time) / (60 * 60 * 24)
                if delta_days > 14 and 's390x' not in f['arch']:
                    raise ValueError(f"expected {modified_time_str} to be within 2 weeks of {target}")
                else:
                    print(f" {delta_days} days", end='')
            if checksums is not None and released_recently(d, maxage_days=maxage_days):
                # Real verification of the hosted bytes against the trusted
                # checksums (e.g. from https://pypy.org/checksums). We only do
                # this for recently-released files to avoid re-downloading the
                # whole back-catalogue on every run.
                expected = checksums.get(f['filename'])
                if expected is None:
                    raise ValueError(
                        f"no sha256 for '{f['filename']}' in the checksums file")
                actual = hashlib.sha256(r.read()).hexdigest()
                if actual != expected:
                    raise ValueError(
                        f"sha256 mismatch for '{f['filename']}': "
                        f"hosted {actual} != checksums {expected}")
                if verbose > 0:
                    print(' sha256-ok', end='')
            if verbose > 0:
                print(f' ok')
        if verbose > 0:
            print(f"{d['python_version']} {d['pypy_version']} ok")


# sha256-verify only downloads from releases made within this many days, so a
# routine run does not re-download the entire back-catalogue of releases.
CHECKSUM_MAX_AGE_DAYS = 31


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        'filename', nargs='?',
        help="local versions.json to check against https://buildbot.pypy.org/mirror/; "
             "if omitted, download versions.json from buildbot and check "
             "https://downloads.python.org/pypy/")
    parser.add_argument(
        '--nightly-only', action='store_true',
        help="only check the nightly builds")
    parser.add_argument(
        '--checksums', metavar='PATH_OR_URL',
        default='https://pypy.org/checksums',
        help="checksums file (local path or http(s) URL) holding the trusted "
             "sha256 values; defaults to %(default)s. Files from releases made in "
             "the last MAXAGE days are downloaded and their "
             "sha256 is verified against it. Pass an empty string to skip "
             "checksum verification")
    parser.add_argument(
        '--maxage', metavar='CHECKSUM_MAX_AGE_DAYS',
        default=CHECKSUM_MAX_AGE_DAYS, type=int,
        help="maxage in days to check the checksums, should not be too large to "
            "prevent downloading the archives")
    args = parser.parse_args()

    checksums = load_checksums(args.checksums or None)

    if args.filename:
        print(f'checking local file "{args.filename}"')
        with open(args.filename) as fid:
            data = json.loads(fid.read())
        check_versions(data, 'https://buildbot.pypy.org/mirror/', verbose=1,
                       nightly_only=args.nightly_only, checksums=checksums, maxage_days=args.maxage)
    else:
        print('downloading versions.json')
        response = request.urlopen('https://buildbot.pypy.org/pypy/versions.json')
        assert_equal(response.getcode(), 200)
        data = json.loads(response.read())
        check_versions(data, None, verbose=1, checksums=checksums, maxage_days=args.maxage)
    check_tags(data)
    print('ok')
