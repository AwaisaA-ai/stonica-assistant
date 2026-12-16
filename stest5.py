import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
from actions.file_manager import file_manager

print("== search no base, query awais ==")
r = file_manager({"action":"search","query":"awais"})
print(r[:1000])
print()
print("== search desktop awais ==")
r = file_manager({"action":"search","filename":"awais","path":"desktop"})
print(r[:500])
