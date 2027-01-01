import openpyxl, csv, pathlib, collections
estat = "data/raw/estat_retail_202611_19b912d5f7fd.xlsx"
wb=openpyxl.load_workbook(estat, read_only=True, data_only=True)
ws=wb[wb.sheetnames[0]]
rows=list(ws.iter_rows(values_only=True))
wb.close()
print("sheets/dims rows", len(rows))
for i in range(0,13):
    print(f"--- row {i} (0-based) len={len(rows[i])}")
    print(rows[i][:20])
print("=== data rows sample ===")
for r in rows[11:20]:
    print(r[:16])
# mapping
mapped={}
with open("mapping.csv",encoding="utf-8-sig") as f:
    for row in csv.DictReader(f): mapped[row["item_code"]]=row
print(f"mapped codes: {len(mapped)}")
unmapped={}
for r in rows[11:]:
    if len(r)<=15 or r[9] is None: continue
    code=str(r[9]).strip()
    if code in mapped: continue
    # columns: try name candidates
    unmapped.setdefault(code, []).append(r)
print(f"UNMAPPED distinct codes: {len(unmapped)} total rows {sum(len(v) for v in unmapped.values())}")
for code in sorted(unmapped, key=lambda x:(len(x),x)):
    r=unmapped[code][0]
    print(code, "| cols:", r[:16])
