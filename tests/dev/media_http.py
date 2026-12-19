"""Read-only media response contract. Always use loopback addresses."""
from contextlib import closing
import hashlib
from http.client import HTTPConnection
from urllib.parse import quote

def get(path, status=200, method='GET', port=4281, **headers):
    assert port in (4280,4281)
    with closing(HTTPConnection('127.0.0.1', port, timeout=15)) as c:
        c.request(method,path,headers=headers)
        r=c.getresponse()
        b=r.read()
        h={n.lower():v for n,v in r.getheaders()}
        assert r.status==status, (method,path,r.status,status)
        assert 'noindex' in h['x-robots-tag'] and 'no-store' in h['cache-control']
        return b,h

def media_response(path, port=4281):
    full,h=get(path,port=port)
    tag='"'+hashlib.sha256(full).hexdigest()+'"'
    length=str(len(full))
    assert h.get('etag')==tag and h['accept-ranges']=='bytes', (path,list(h))
    head,hh=get(path,method='HEAD',port=port)
    assert not head and hh['content-length']==h['content-length']==length
    assert all(hh[key]==h[key] for key in ('content-type','accept-ranges','etag'))
    for match in (tag, '*', '"other", W/'+tag):
        body,headers=get(path,304,port=port,**{'If-None-Match':match,'Range':'bytes=1-2'})
        assert not body and headers['etag']==tag
    for spec,s,e in [('1-9',1,9),('5-',5,len(full)-1),('-4',len(full)-4,len(full)-1),('1-999999999',1,len(full)-1)]:
        body,hh=get(path,206,port=port,**{'Range':'bytes='+spec,'If-Range':tag})
        assert hh['content-range']==f'bytes {s}-{e}/{length}' and hh['etag']==tag
        assert str(len(body))==hh['content-length'] and body==full[s:e+1]
    for spec in ('-0',length+'-'):
        assert get(path,416,port=port,Range='bytes='+spec)[1]['content-range']=='bytes */'+length
    for stale in ['"other"', 'W/'+tag]:
        assert get(path,port=port,**{'Range':'bytes=2-8','If-Range':stale})[0]==full
    assert get(path,port=port,Range='bytes=1-2,5-8')[0]==full
    assert get(path,port=port,Range='items=3-4')[0]==full
    assert get(path,port=port,**{'If-None-Match':'"miss"'})[0]==full
    return tag

def legacy_korean(want):
    url='/wp-content/uploads/2026/12/'+quote('서울')+'.png'
    for path in (url,url.lower(),url.replace('%EC','%ec')):
        assert get(path)[0]==want
        media_response(path)
    for bad in ('..%2F','%5c','%00','%2e%2e/', '%252e%252e/'):
        get('/wp-content/uploads/'+bad+'missing.png',404)
    print('Korean media URL, conditional GET, ETag, HEAD, Range and 416 OK',flush=True)
