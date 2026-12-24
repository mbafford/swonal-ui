import sys; import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from adb_watchdog import blocked
L=lambda ip,st,rx:f"1: 670C0B0A:15B3 {ip}:CF38 {st} 00000000:{rx:08X} 0"
t=lambda *r:blocked("hdr\n"+"\n".join(r))
A,B="0B0B0A0A","01010A0A"
assert t(L(A,"01",0))==set()                       # healthy session
assert t(L(A,"01",0),L(A,"01",32))=={A}            # dead session blocks reconnect
assert t(L(A,"01",0),L(B,"01",32))==set()          # other machine waits its turn
assert t(L(A,"08",52))=={A}                        # unread, nobody served
assert t(L(A,"01",0),L(A,"08",1))==set()           # port scan
print("rule tests ok")
