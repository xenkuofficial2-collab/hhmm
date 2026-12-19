import struct,sys
u32=lambda v:struct.pack('<I',v)
def wstr(s):
    b=(s+'\0').encode('utf-16-le'); return u32(len(b)|0x80000000)+b
def build(unref=False, pad=0, dlg=("こんにちは\n世界",), name_str="Alice"):
    names=["maliescenario","_ms_message","MALIE_NAME","MALIE_LABLE","tag","FrameLayer_SendMessage","System_GetResult","MALIE_END"]
    ids={n:0x100+i for i,n in enumerate(names)}
    # data region
    data=b""; offs={}
    def add(s):
        nonlocal data
        offs[s]=len(data); data+=(s+'\0').encode('utf-16-le')
    add(name_str)
    if unref: add("unused junk string")
    add("■シナリオ終了\n")
    # code
    code=b""; fo={}
    code+=bytes([0x0B]); fo['maliescenario']=len(code); code+=bytes([0x0B])
    code+=bytes([0x09,offs[name_str]]); code+=bytes([0x2D])+u32(ids['MALIE_NAME'])
    code+=bytes([0x08])+u32(0); code+=bytes([0x2D])+u32(ids['_ms_message'])
    code+=bytes([0x2D])+u32(ids['MALIE_END']); code+=bytes([0x33,0])
    for n in names: fo.setdefault(n,0)
    out=u32(1)+wstr("debug")+u32(6)+u32(4)+u32(0)+u32(0)*4
    out+=u32(0x12345678)+u32(len(names))
    for n in names: out+=wstr(n)+u32(ids[n])+u32(0)+u32(fo[n])
    out+=u32(1)+wstr("_start")+u32(1)
    out+=u32(len(data))+data
    out+=u32(len(code))+code
    lines=[]; off=0; idx=b""; payload=b""
    for d in dlg:
        b=(d+"\0").encode('utf-16-le'); 
        idx+=struct.pack('<ii',off,len(b)-2); payload+=b; off+=len(b)
    out+=u32(len(dlg))+idx+u32(off)+payload
    return out+b"\0"*pad
if __name__=="__main__":
    for name,kw in {"a_plain":{}, "b_unref":{"unref":True}, "c_pad":{"pad":1000}}.items():
        open(f"/tmp/fx/{name}.bin","wb").write(build(**kw))
