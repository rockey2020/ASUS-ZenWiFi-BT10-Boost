"""Offline station continuity and queue status replay with the production HTTP helpers."""
import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import tempfile

router = Path(__file__).resolve().parents[1] / 'asuswrt/release/src/router'
code = r'''
#include <assert.h>
#include <json.h>
#include "httpd/bt10_station.h"
static char *bt10_snapshot_text(const char *path) { (void)path; return NULL; }
#include "httpd/bt10_bh_status.h"
static void command(sqlite3 *db, const char *sql) {
    assert(sqlite3_exec(db,sql,NULL,NULL,NULL) == SQLITE_OK);
}
static void read_rows(void) {
    struct bt10_station_sample s = bt10_station_read("sta.db","02:00:00:00:00:01",
        "02:00:00:00:00:AF",1800000000,60);
    bt10_station_json(stdout,s);
    putchar('\n');
}
int main(void) {
    sqlite3 *db;
    char sql[512];
    assert(sqlite3_open("sta.db",&db)==SQLITE_OK);
    command(db,"CREATE TABLE DATA_INFO(data_id INTEGER PRIMARY KEY, data_time TIMESTAMP,"
               "node_mac TEXT,sta_mac TEXT,sta_tbyte REAL,sta_rbyte REAL,sta_tx REAL,sta_rx REAL,sta_band TEXT)");
    read_rows();
    for(int i=0;i<10;i++) {
        snprintf(sql,sizeof(sql),"INSERT INTO DATA_INFO VALUES(%d,%d,'02:00:00:00:00:01',"
                 "'02:00:00:00:00:af',%.6f,%.6f,6917.6,5188.2,'6G')",
                 i,1800000000-i*60,5000.-39.375*i,2500.-19.6875*i);
        command(db,sql);
        /* Insert the next older sample while the latest stays fixed. */
        command(db,"UPDATE DATA_INFO SET data_id=-data_id WHERE data_id>0");
        read_rows();
    }
    const char *bad[] = {"data_time=0","data_time=1799999760","data_time=1799999660",
        "sta_tbyte=9000","sta_rbyte=NULL","sta_band='5G'","sta_rbyte='oops'"};
    for(unsigned j=0;j<sizeof(bad)/sizeof(*bad);j++){
        command(db,"BEGIN");
        snprintf(sql,sizeof(sql),"UPDATE DATA_INFO SET %s WHERE data_id=-5",bad[j]);
        command(db,sql);
        command(db,"COMMIT");
        read_rows();
        command(db,"UPDATE DATA_INFO SET data_time=1799999700,sta_tbyte=4803.125,"
                   "sta_rbyte=2401.5625,sta_band='6G' WHERE data_id=-5");
    }
    command(db,"UPDATE DATA_INFO SET sta_tbyte=5000,sta_rbyte=2500");
    read_rows();
    command(db,"UPDATE DATA_INFO SET data_time=data_time-900");
    read_rows();
    sqlite3_close(db);
    char report[]="uptime_ms=10000 ports=1\n"
        "down dev=wds0.1 links=3 group=d020000000001-020000000002-3 state=regulating "
        "tx_kbit=8000000 rx_kbit=100000 q_kbit=7840000 rtt_us=1234 backlog=400 drops=2 "
        "dt_ms=5000 retry=18 prev_kbit=8300000 rate_kbit=8300000 air_busy=1 saved_kbit=8300000 "
        "coverage_pct=98 reason=hold active_mask=3 rtt_p95_us=3126 rtt_n=12 local_busy=1 "
        "tx_bytes=5000000000 q_bytes=4900000000 air_us=6543210 qos=1 coexist=2 cov30=97 cov_n=8 share_pct=70 filled=6 other=discard\n"
        "node mac=020000000003 reason=mlo detail=scb_peer qos=1 rtt_us=902 rtt_p95_us=-1 rtt_n=1\n";
    char stale[]="uptime_ms=1 ports=0\n", future[]="uptime_ms=99999 ports=0\n",
        short_report[]="uptime_ms=9000 ports=1\n", malformed[]="uptime_ms=9000 ports=0\nnode mac=abc reason=<x>\n";
    assert(!bt10_bhd_status());
    assert(!bt10_bhd_rows(stale,10000) && !bt10_bhd_rows(future,10000));
    assert(!bt10_bhd_rows(short_report,10000) && !bt10_bhd_rows(malformed,10000));
    json_object *o=bt10_bhd_rows(report,10001);
    assert(o);
    puts(json_object_to_json_string(o));
    json_object_put(o);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp) / 'test.c'
    src.write_text(code)
    cc = shlex.split(os.getenv('CC','cc'))
    libs = shlex.split(os.getenv('PROBE_LIBS','')) or shlex.split(
        sp.check_output(['pkg-config','--cflags','--libs','json-c'],text=True))
    run = shlex.split(os.getenv('PROBE_RUN',''))
    sp.run([*cc,'-std=gnu99','-O2','-Wall','-Wextra','-Werror','-I',str(router),
            '-I',str(router/'sqlite'),str(src),*libs,'-l:libsqlite3.so.0','-o','test'],cwd=tmp,check=True)
    output = sp.check_output([*run,'./test'],text=True,cwd=tmp)
    records = list(map(json.loads,output.splitlines()))
    for i, item in enumerate(records[:11]):
        d = item['data']
        assert item['rows'] == i
        assert d['tx'] == ('5.25' if i >= 2 else None)
        assert d['rx'] == ('2.625' if i >= 2 else None)
        assert d['avg_tx'] == ('5.25' if i == 10 else None)
        assert d['avg_rx'] == ('2.625' if i == 10 else None)
    for item in records[11:18]:
        assert item['data']['avg_tx'] is None and item['data']['tx']=='5.25', item
    assert records[18]['data']['avg_tx']=='0' and records[18]['data']['rx']=='0'
    assert records[19]['rows']==0 and records[19]['phy']['tx'] is None
    port, node = records[20]
    assert port['group']=='d020000000001-020000000002-3' and port['dt_ms']==5000
    assert port['tx_bytes']==5000000000 and port['coverage_pct']==98 and 'other' not in port
    assert (port['air_us'],port['backlog'],port['drops'])==(6543210,400,2)
    assert node['reason']=='mlo' and node['detail']=='scb_peer' and 'rtt_p95_us' not in node
    assert [port[k] for k in ['qos','coexist','cov30','cov_n','share_pct','filled']]==[1,2,97,8,70,6]
    assert node['qos']==1 and 'coexist' not in node
    print('PASS 0–10 station samples, gaps/resets, idle, stale DB, queue coverage and isolated node RTT')
