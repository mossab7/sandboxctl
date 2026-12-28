"""Use real Linux routing and firewall operations in a disposable private network."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from appsbx import network_helper as helper

SERVER = """
import socket, struct, threading
def dns():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(('192.0.2.1', 53))
    ready.set()
    while True:
        request, addr = s.recvfrom(1024)
        end = request.index(b'\\0', 12) + 5
        s.sendto(request[:2]+bytes.fromhex('81800001000100000000')+request[12:end]+
                 bytes.fromhex('c00c00010001000000050004')+socket.inet_aton('198.51.100.1'), addr)
ready = threading.Event()
threading.Thread(target=dns, daemon=True).start()
ready.wait()
s = socket.socket()
s.bind(('198.51.100.1', 8000))
s.listen()
print('ready',flush=True)
while True:
    conn, addr = s.accept()
    assert addr[0] == '192.0.2.2', addr
    conn.sendall(b'appsbx')
    conn.close()
    print('connected',flush=True)
"""

GUEST = """
import socket, time, os
assert os.getuid() == 1000
assert socket.gethostbyname('demo.test') == '198.51.100.1'
with socket.create_connection(('198.51.100.1',8000), timeout=3) as s:
    assert s.recv(64) == b'appsbx'
time.sleep(2.5)
for host in ['10.200.54.1','198.51.100.1']:
    try:
        socket.create_connection((host,8000),timeout=1).close()
    except OSError:
        continue
    raise RuntimeError('unexpected connectivity to '+host)
"""


def run(*args):
    return subprocess.check_output(args, text=True)


def lab():
    # This function only runs under unshare with a fresh loopback-only stack.
    if os.getuid() or Path('/proc/self/uid_map').read_text().split() != ['0',sys.argv[1],'1']:
        raise RuntimeError('expected disposable unprivileged user namespace')
    if socket.if_nameindex() != [(1, 'lo')]:
        raise RuntimeError('expected private network')
    run('mount', '-t', 'tmpfs', 'tmpfs', '/run')
    run('ip', 'netns', 'add', 'uplink')
    peer = ['ip','netns','exec','uplink']
    run('ip','link','add','wan0','type','veth','peer','name','router','netns','uplink')
    run('ip','addr','add','192.0.2.2/24','dev','wan0')
    run('ip','link','set','wan0','up')
    run('ip','route','add','default','via','192.0.2.1','dev','wan0')
    run(*peer,'ip','addr','add','192.0.2.1/24','dev','router')
    run(*peer,'ip','addr','add','198.51.100.1/32','dev','router')
    run(*peer,'ip','link','set','router','up')
    # Lower-priority interface remains available when wan0 disappears.
    run('ip','link','add','spare','type','dummy')
    run('ip','link','set','spare','up')
    run('ip','route','add','default','dev','spare','metric','500')
    run('nft','add','table','ip','observe')
    run('nft','add','chain','ip','observe','forward','{ type filter hook forward priority -200; }')
    run('nft','add','rule','ip','observe','forward','oifname','spare',
        'ip','daddr','198.51.100.1','counter')
    # A neighbour on the uplink must not be able to route through this host.
    run('ip','addr','add','203.0.113.1/24','dev','spare')
    run('ip','neigh','add','203.0.113.9','lladdr','02:00:00:00:00:09','dev','spare')
    run(*peer,'ip','route','add','203.0.113.0/24','via','192.0.2.2')
    run('nft','add','rule','ip','observe','forward','ip','daddr','203.0.113.9','counter')
    run('nft','add','chain','ip','observe','sent','{ type filter hook postrouting priority 0; }')
    run('nft','add','rule','ip','observe','sent','ip','daddr','203.0.113.9','counter')
    forwarding = lambda name: Path('/proc/sys/net/ipv4/'+name).read_text().strip()
    Path('/proc/sys/net/ipv4/ip_forward').write_text('1')
    Path('/proc/sys/net/ipv4/ip_forward').write_text('0')
    during = {}
    before = run('ip','-j','rule')
    with socket.socket() as listener, tempfile.TemporaryDirectory() as tmp:
        listener.bind(('',8000))
        listener.listen()
        dns = Path(tmp)/'resolv.conf'
        dns.write_text('nameserver 192.0.2.1\noptions timeout:1 attempts:1\n')
        server = subprocess.Popen([*peer,sys.executable,'-u','-c',SERVER],stdout=subprocess.PIPE,text=True)
        try:
            assert server.stdout.readline().strip() == 'ready'
            def disconnect():
                if server.stdout.readline().strip() == 'connected':
                    during['forwarding'] = [forwarding(n) for n in
                        ('ip_forward','conf/wan0/forwarding','conf/appsbx-h54/forwarding','conf/spare/forwarding')]
                    run(*peer,sys.executable,'-c',"import socket;"
                        "socket.socket(socket.AF_INET,socket.SOCK_DGRAM).sendto(b'x',('203.0.113.9',9))")
                    during['reached'] = run('nft','list','chain','ip','observe','forward')
                    during['sent'] = run('nft','list','chain','ip','observe','sent')
                    run('ip','link','set','wan0','down')
            thread = threading.Thread(target=disconnect,daemon=True)
            thread.start()
            # Only one host ID is mapped. Replace the host account transition,
            # retaining real netns entry and actual Bubblewrap UID/GID mapping.
            def child(netns, uid, gid, command):
                return ['nsenter','--net=/run/netns/'+netns,'--',*command]
            with patch.object(helper,'_child_command',child), patch.dict(os.environ,SUDO_UID=sys.argv[1]):
                status = helper.main(['run','--profile-id','54','--netns','appsbx-54',
                    '--host-veth','appsbx-h54','--subnet','10.200.54.0/30','--route-table','10254',
                    '--egress','test','--interface','wan0','--gateway','192.0.2.1','--dns','192.0.2.1',
                    '--','bwrap','--unshare-user','--uid','1000','--gid','1000','--die-with-parent',
                    '--unshare-pid','--cap-drop','ALL','--clearenv','--ro-bind','/usr','/usr',
                    '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--proc','/proc',
                    '--dev','/dev','--ro-bind',str(dns),'/etc/resolv.conf','--','/usr/bin/python3','-c',GUEST])
            assert status == 0, status
            thread.join(timeout=2)
            assert not thread.is_alive()
            assert during['forwarding'] == ['0','1','1','0'], during
            assert 'ip daddr 203.0.113.9 counter packets 1 ' in during['reached'], during
            assert 'ip daddr 203.0.113.9 counter packets 0 ' in during['sent'], during
            assert forwarding('conf/wan0/forwarding') == forwarding('ip_forward') == '0'
            assert not list(Path('/run/appsbx').glob('forwarding-*'))
            assert 'UP' not in json.loads(run('ip','-j','link','show','wan0'))[0]['flags']
            assert 'counter packets 0 bytes 0' in run('nft','list','chain','ip','observe','forward')
            assert run('ip','-j','rule') == before
            assert 'appsbx' not in run('ip','netns','list')
            assert 'appsbx' not in run('nft','list','tables')
            assert 'appsbx' not in run('ip','link')
            assert '10254' not in run('ip','-4','route','show','table','all')
        finally:
            server.terminate()
            server.wait(timeout=3)
            run('ip','netns','del','uplink')


class OnlineLabTests(unittest.TestCase):
    def test_real_packets_and_teardown(self):
        env = dict(os.environ, PATH='/usr/sbin:/usr/bin:/sbin:/bin')
        if os.getuid() == 0 or not all(shutil.which(t,path=env['PATH']) for t in ('ip','nft','unshare','bwrap')):
            self.skipTest("requires non-root Linux namespace tools")
        subprocess.run(['unshare','-Urnm',sys.executable,__file__,str(os.getuid())],
                       check=True,timeout=30,env=env)


if __name__ == '__main__':
    lab()
