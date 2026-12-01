"""Docker liveness: DB required; external Graph/LLM outages are nonfatal."""
import json,urllib.request

def main():
 try:
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
  with opener.open('http://127.0.0.1:8080/health',timeout=7) as response:
   data=json.load(response)
  return 0 if data.get('database')=='ok' and data.get('status') in ('ok','degraded') else 1
 except Exception:return 1
if __name__=='__main__':raise SystemExit(main())
