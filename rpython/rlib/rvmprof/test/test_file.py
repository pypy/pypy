from __future__ import print_function

import os
import json
import socket
import time
import urllib2, py
from os.path import join

RVMPROF = py.path.local(__file__).join('..', '..')

def compare_version(package):
    # return the version to compare: 'master' or latest release
    return 'master'
    url = "https://pypi.org/pypi/{}/json".format(package)
    return json.loads(urllib2.urlopen(url).read())['info']['version']

def github_raw_file(repo, path, ref):
    url = "https://raw.githubusercontent.com/{repo}/{ref}/{path}"
    return url.format(repo=repo, path=path, ref=ref)

def download(url):
    # raw.githubusercontent.com now and then answers "503 Backend.max_conn
    # reached": try up to 3 times on server errors and timeouts
    for delay in [2, 4, None]:
        try:
            return urllib2.urlopen(url, timeout=60).read()
        except (urllib2.URLError, socket.error) as e:
            if isinstance(e, urllib2.HTTPError):
                transient = e.code >= 500
            else:
                transient = 'timed out' in str(e)
            if delay is None or not transient:
                raise
            print('%s: %s, retrying' % (url, e))
            time.sleep(delay)

def get_list_of_files(shared):
    files = list(shared.visit('*.[ch]'))
    # in PyPy we checkin the result of ./configure; as such, these files are
    # not in github or different and can be skipped
    files.remove(shared.join('libbacktrace', 'config-x86_32.h'))
    files.remove(shared.join('libbacktrace', 'config-x86_64.h'))
    files.remove(shared.join('libbacktrace', 'gstdint.h'))
    try:
        files.remove(shared.join('libbacktrace', 'config.h'))
    except ValueError:
        pass # might not be there
    # carry local patches: get_stack_trace() walks the shadow stack under
    # RPYTHON_VMPROF instead of returning 0, and the RPython half of the file
    # is made to compile at all, so that faulthandler works on win32.  Drop
    # these once the same changes are released upstream
    files.remove(shared.join('vmprof_win.c'))
    files.remove(shared.join('vmprof_win.h'))
    return files

def test_same_file():
    shared = RVMPROF.join('src', 'shared')
    files = get_list_of_files(shared)
    assert files, 'cannot find any C file, probably the directory is wrong?'
    no_matches = []
    version = compare_version('vmprof')
    print()
    print('comparing to vmprof %s' % version)
    for file in files:
        path = file.relto(shared)
        url = github_raw_file("vmprof/vmprof-python", "src/%s" % path, version)
        source = download(url)
        dest = file.read()
        shortname = file.relto(RVMPROF)
        if source == dest:
            print('%s matches' % shortname)
        else:
            print('%s does NOT match' % shortname)
            no_matches.append(file)
    #
    if no_matches:
        print()
        print('The following file did NOT match')
        for f in no_matches:
            print('   ', f.relto(RVMPROF))
        raise AssertionError("some files were updated on github, "
                             "but were not copied here")
