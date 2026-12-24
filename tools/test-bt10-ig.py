#!/usr/bin/env python3
"""Exercise the BT10 Instant Guard guest migration twice per synthetic list."""
from pathlib import Path
import itertools
import os
import shlex
import subprocess as sp
import tempfile

rc = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router/rc'
init = (rc / 'init.c').read_text(encoding='latin1')
assert 'bt10_migrate_ig_guests(nvram_safe_get("ig_guest_client_list"));' in init
start = init.index('static void bt10_migrate_ig_guests(')
code = r'''
#include <stdio.h>
#include <assert.h>
#include <string.h>
static char result[8192];
static int writes;
static void nvram_set(const char *key, const char *value) {
    assert(!strcmp(key, "ig_guest_client_list") && strlen(value) < 4096);
    assert(!writes++);
    strcpy(result,value);
}
''' + init[start:init.index('\n}', start)+2] + r'''
int main(void) {
    char line[8192];
    while (fgets(line, sizeof(line), stdin)) {
        line[strcspn(line,"\n")]=0;
        strcpy(result,line);
        writes=0;
        bt10_migrate_ig_guests(line);
        assert(writes==!!strcmp(result,line));
        writes=0;
        bt10_migrate_ig_guests(result);
        assert(!writes);
        puts(result);
    }
}
'''
old = '<a>example>>100>1'
rows = [(old, old + '>0'), ('<b>example>test>123>1>1',)*2,
        ('<c>example>test>123>0>0',)*2, ('<extra>x>y>2>1>1>future',)*2,
        ('<short>record',)*2, ('<',)*2]
cases = [('', '')]
for n in range(1, 4):
    for group in itertools.product(rows, repeat=n):
        cases.append(tuple(map(''.join, zip(*group))))
for size in (4092, 4093, 4094, 4095, 4096, 4097):
    value = '<' + 'x' * (size - len(old) - 1) + old
    cases.append((value, value + '>0' if size <= 4093 else value))
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'check'
    sp.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
            '-O2', '-x', 'c', '-', '-o', exe], input=code, text=True, check=True)
    result = sp.run([*shlex.split(os.getenv('IG_RUNNER', '')), exe], check=True,
                    input=''.join(row + '\n' for row, _ in cases), text=True,
                    stdout=sp.PIPE)
    assert result.stdout.splitlines() == [expected for _, expected in cases]
print('PASS', len(cases), 'Instant Guard legacy, mixed, existing, unknown and full lists, two boots each')
