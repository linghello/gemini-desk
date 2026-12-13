"""Typed scenes. JavaScript can return draw instructions, never file paths or shell commands."""
import json,math,re
from files import IMAGES,Problem
from media import valid_name,number

TYPES={"title","split","cutin","flash","particles","spectrum","rect","ellipse","line","polygon","image"}
def layer(obj,fs=None,refs=0):
    if not isinstance(obj,dict) or not isinstance(obj.get("type"),str) or obj["type"] not in TYPES:
        raise Problem("图层类型仅支持 "+", ".join(sorted(TYPES)))
    if set(obj)-set("type start end x y w h angle color accent opacity text font size side path source count points stroke motion".split()):
        raise Problem("图层包含未知选项，请查看特效说明。")
    item=dict(obj)
    kind=item["type"]
    for key,lo,hi in (("start",0,1800),("end",0,1800),("x",-2,3),("y",-2,3),("w",.001,5),("h",.001,5),
            ("opacity",0,1),("angle",-360,360),("size",.005,.6),("stroke",0,.1),("count",1,200)):
        if key in item:number(item[key],lo,hi,key)
    if item.get("end",1800)<=item.get("start",0):raise Problem("图层结束时刻必须晚于开始。")
    for key in ("color","accent"):
        if key in item and (not isinstance(item[key],str) or not re.fullmatch("#[a-fA-F0-9]{6}",item[key])):
            raise Problem("颜色应为 #RRGGBB。")
    if "text" in item and (not isinstance(item["text"],str) or len(item["text"])>100 or not item["text"].isprintable()):
        raise Problem("标题请使用 1 至 100 个可见字符。")
    if item.get("font","brush") not in ("brush","bold","kai") or item.get("side","right") not in ("left","right"):
        raise Problem("font 选 brush、kai 或 bold，side 选 left 或 right。")
    if item.get("motion","in") not in ("in","still","zoom","pan","write"):
        raise Problem("motion 仅支持 in、still、zoom、pan 或 write。")
    if "points" in item:
        pts=item["points"]
        if not isinstance(pts,list) or not 4<=len(pts)<=64 or len(pts)%2:raise Problem("points 需要 2 至 32 组坐标。")
        for v in pts:number(v,-2,3,"坐标")
    if "path" in item:
        if fs is None:raise Problem("自定义绘图不能指定文件，只能引用剪辑单中授权的图片。")
        item["path"]=valid_name(fs,item["path"],IMAGES)
    if "source" in item and (fs is not None or type(item["source"])!=int or not 0<=item["source"]<refs):
        raise Problem("source 需要指定已声明的图片序号。")
    if kind in ("split","image") and not ("path" in item or "source" in item):
        raise Problem("分屏和图片图层需要指定图片。")
    return item

def effects(fs,raw,script):
    if not isinstance(raw,str) or len(raw)>130000 or not isinstance(script,str) or len(script)>20000:
        raise Problem("图层或自定义绘图脚本过长。")
    try:a=json.loads(raw or "[]")
    except (ValueError,TypeError,RecursionError):raise Problem("effects_json 需要是 JSON 数组。") from None
    if not isinstance(a,list) or len(a)>160:raise Problem("单次最多 160 个图层。")
    layers=tuple(layer(x,fs) for x in a)
    if len({x["path"] for x in layers if "path" in x})>48:raise Problem("图层最多使用 48 张图片。")
    if any(x["type"]=="flash" and x.get("end",1800)-x.get("start",0)>1.0 for x in layers):
        raise Problem("红白过渡应指定起止时间，单次不超过 1 秒。")
    return layers,script.strip()

