import openpyxl
def esc(x): return str(x).encode('unicode_escape').decode() if x is not None else ''
wb=openpyxl.load_workbook("data/raw/mext_honhyo_0d5a77077dd6.xlsx", read_only=True, data_only=True)
ws=wb["表全体"]; foods={}
for row in ws.iter_rows(values_only=True):
    if not row or len(row)<5 or row[1] is None: continue
    foods[str(row[1]).strip()]=row[3]
wb.close()
for fid in ["01069","10140","07165","07178","07187","07134","07070","14006","17044","03003","17012","17007","17016","01117","13040","07020","07021","07022","06235","06236","17036","17042","17029","17032"]:
    print(fid, esc(foods.get(fid,"<NOT FOUND>")))
# search fall花生 / 梅干し / もち / ちくわ
for kw in ["落花生","梅干し","ちくわ","こんぶ漬","はいこり"]:
    print(f"\n## {esc(kw)}")
    for fid,name in foods.items():
        if kw in str(name): print(fid, esc(name))
