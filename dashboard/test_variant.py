import pathlib, subprocess, time, urllib.parse, urllib.request, json, os, sys, signal
p = pathlib.Path("dashboards/all_data.yml")
orig = p.read_text(encoding="utf-8")
variant = orig.replace(
    """      query: |
        SELECT 'All' AS "地域"
        UNION ALL
        SELECT DISTINCT "地域" FROM preprocess
        WHERE '{{ filters.prefecture }}' = 'All' OR "都道府県" = '{{ filters.prefecture }}'
        ORDER BY 1""",
    """      query: |
        SELECT DISTINCT "地域" FROM preprocess
        WHERE '{{ filters.prefecture }}' = 'All' OR "都道府県" = '{{ filters.prefecture }}'
        ORDER BY 1"""
)
assert variant != orig, "replace failed"
p.write_text(variant, encoding="utf-8")
print("--- variant ---")
print(variant)
srv = subprocess.Popen(["dac", "serve", "--dir", ".", "--port", "8323"], stdout=open("/tmp/dac-serve.log", "w"), stderr=subprocess.STDOUT)
try:
    time.sleep(3)
    name = urllib.parse.quote("全データ（preprocess）")
    for pref in ["東京都", "All"]:
        req = urllib.request.Request(
            f"http://localhost:8323/api/v1/dashboards/{name}/filters/region/options",
            data=json.dumps({"filters": {"prefecture": pref}}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            print(pref, r.status, r.read().decode()[:600])
finally:
    srv.terminate()
    try: srv.wait(timeout=5)
    except subprocess.TimeoutExpired: srv.kill()
    p.write_text(orig, encoding="utf-8")
    print("restored")
