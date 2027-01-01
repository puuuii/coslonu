import openpyxl, csv, json
def esc(x):
    return str(x).encode('unicode_escape').decode() if x is not None else ''
estat="data/raw/estat_retail_202611_19b912d5f7fd.xlsx"
wb=openpyxl.load_workbook(estat, read_only=True, data_only=True)
ws=wb[wb.sheetnames[0]]; rows=list(ws.iter_rows(values_only=True)); wb.close()
mapped=set()
with open("mapping.csv",encoding="utf-8-sig") as f:
    for r in csv.DictReader(f): mapped.add(r["item_code"])
out=[]
for r in rows[11:]:
    if len(r)<=15 or r[9] is None: continue
    code=str(r[9]).strip()
    if code in mapped: continue
    out.append((code, r[10], r[11]))
print(f"unmapped={len(out)}")
for code,name,unit in out:
    print(code, esc(name), "|", esc(unit))
