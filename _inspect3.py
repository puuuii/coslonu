import openpyxl
def esc(x): return str(x).encode('unicode_escape').decode() if x is not None else ''
wb=openpyxl.load_workbook("data/raw/mext_honhyo_0d5a77077dd6.xlsx", read_only=True, data_only=True)
ws=wb["表全体"]; foods=[]
for row in ws.iter_rows(values_only=True):
    if not row or len(row)<5 or row[1] is None: continue
    foods.append((str(row[1]).strip(), row[3]))
wb.close()
def search(kw, limit=60):
    hits=[f for f in foods if kw in str(f[1])]
    print(f"\n## {esc(kw)} ({len(hits)})")
    for fid,name in hits[:limit]: print(fid, esc(name))
for kw in ["いくら","イクラ","すじこ","鮭","さけ","卵","植物油脂","なたね油","キャノーラ","こめ油","オリーブ油","サラダ油","ごま油","植物油","デラウェア","巨峰","シャインマスカット","濃口","うすくち","たまり","いしこ","しろしょう","はししょう","照り","しょうゆ","砂糖","上白糖","車麩","食酢","米酢","精製塩","食塩","塩化ナトリウム"]:
    search(kw)
# category 14xxx oils, 17xxx seasonings dump all
print("\n## 140xx-141xx (油脂)")
for fid,name in foods:
    if fid.startswith(("140","141")): print(fid, esc(name))
print("\n## 170xx (調味料) all")
for fid,name in foods:
    if fid.startswith("17"): print(fid, esc(name))
print("\n## 030xx (砂糖類)")
for fid,name in foods:
    if fid.startswith("030"): print(fid, esc(name))
print("\n## 010xx ちくわ周辺")
for fid,name in foods:
    if fid in ("01068","01069","01070","01071","01072","01073"): print(fid, esc(name))
print("\n## 10xxx 魚卵")
for fid,name in foods:
    if "卵" in str(name) and fid.startswith("10"): print(fid, esc(name))
