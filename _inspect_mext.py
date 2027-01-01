import openpyxl, json
def esc(x): return str(x).encode('unicode_escape').decode() if x is not None else ''
wb=openpyxl.load_workbook("data/raw/mext_honhyo_0d5a77077dd6.xlsx", read_only=True, data_only=True)
print(wb.sheetnames)
ws=wb["表全体"]
rows=ws.iter_rows(values_only=True)
for idx,row in enumerate(rows):
    if idx<15:
        print(f"--- row {idx}")
        print([esc(c) for c in row[:12]])
    if idx>=15: break
# collect all food rows: col1 food_id, col3 name ?
foods=[]
for row in ws.iter_rows(values_only=True):
    if not row or len(row)<5 or row[1] is None: continue
    foods.append((str(row[1]).strip(), row[3], row[2] if len(row)>2 else None))
print(f"foods={len(foods)}")
# search keywords
keywords=["ちくわ","いくら","しらぬひ","ぶどう","メロン","さくらんぼ","食用油","食酢","しょうゆ","しょう油","みそ","砂糖","食塩","塩","アンパン","カレーパン","カップめん","カップ麺","もち","シリアル","蒲焼かまぼこ","魚介","味付","粉ミルク","チーズ","カット野菜","干し","梅干し","こんぶ","はくさい漬","キムチ","野菜漬","食パン","焼き","味噌","マヨネーズ","ケチャップ","ドレッシング","ジャム","カラシ","練り","合せ調味","パスタ","香辛料","ようかん","まんじゅう","たいやき","カステラ","シュークリーム","ロールケーキ","プリン","ビスケット","キャンディ","ゼリー","アイスクリーム","ポテトチップス","ゼリ","無塩","冷凍","コロッケ","ハンバーグ","ぎょうざ","からあげ","焼きそば","キンピラ","いわし","鮨","すし","カルビ","豚カツ","からあげ","やきとり","ハンバーグ","冷凍","ごはん","おでん","ミートボール","ツナ","茶葉","緑茶","茶飲料","インスタント","コーヒー豆","コーヒー飲料","果実飲料","野菜ジュース","コーラ","ノンアルコールビール","熱湯","スポーツドリンク","ミネラルウォーター","ゼリー飲料","清酒","焼酎","チューハイ","ビール","発泡酒","ビール味","ウイスキー","ワイン"]
seen=set()
for kw in keywords:
    hits=[f for f in foods if kw in str(f[1])]
    print(f"\n## {esc(kw)} ({len(hits)})")
    for fid,name,grp in hits[:40]:
        print(fid, esc(name), "|", esc(grp))
wb.close()
