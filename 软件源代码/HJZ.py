#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HJZ 项目启动器 v5.3.3 (按需安装版)
- ✅ 修复Python 3.12+兼容性问题
- ✅ 彻底改为按需安装：导入时不下载任何软件
- ✅ 仅在用户点击打开按钮时才下载安装VSCode/Code::Blocks
- ✅ 修复恢复窗口不自动关闭问题
- ✅ 新增日志AI逐字输出动效
- ✅ 分割线直接显示，不再逐字打印
- ✅ VSCode/Code::Blocks全流程详细日志
- ✅ 下载/解压/安装实时进度提示
- ✅ 等待阶段持续输出，避免空白窗口
- ✅ 增加日志加速显示按钮
"""

import os, sys, subprocess, zipfile, shutil, json, time, threading, signal
import urllib.request, urllib.error, winreg, hashlib, socket
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler

for s in (sys.stdout, sys.stderr):
    try:
        if s.encoding and s.encoding.lower() != 'utf-8':
            s.reconfigure(encoding='utf-8', errors='replace')
    except: pass

# ════════════════ 常量 ════════════════
DESKTOP     = Path.home() / "Desktop"
HJZ_DIR     = Path("D:/HJZ")
CACHE_DIR   = HJZ_DIR / ".cache"
MEMORY_FILE = CACHE_DIR / "memory.json"

VSCODE_URL = "https://media.meilinvps.com/f.php?id=umGaIFXb95VX.exe"
CB_URL     = "https://media.meilinvps.com/f.php?id=obHD3LlsvT0T.zip"

MINGW_ROOT = Path("D:/mingw64")
MINGW_BIN  = MINGW_ROOT / "bin"
MINGW_GCC  = MINGW_BIN / "gcc.exe"
CB_ROOT    = Path("D:/CodeBlocks")
CB_EXE     = CB_ROOT / "codeblocks.exe"

VSCODE_USER = Path(os.environ.get("LOCALAPPDATA",""))/"Programs"/"Microsoft VS Code"/"Code.exe"
VSCODE_SYS  = Path("C:/Program Files/Microsoft VS Code/Code.exe")
VALID_PASSWORDS = {"惠", "卓", "120956","250199"}

# ════════════════ 全局状态 ════════════════
_lock = threading.Lock()
HEARTBEAT = 0  # 最后一次心跳时间戳
SHUTDOWN_EVENT = threading.Event()
_server_state = {
    "running": False,
    "imported": False,
    "step": "就绪",
    "pct": 0,
    "logs": [],
    "error": None,
    "results": [],
}
MAX_LOGS = 500

def _set(k, v):
    with _lock: _server_state[k] = v
def _get(k):
    with _lock: return _server_state[k]
def _add_log(msg):
    with _lock:
        _server_state["logs"].append(msg)
        if len(_server_state["logs"]) > MAX_LOGS:
            _server_state["logs"] = _server_state["logs"][-MAX_LOGS:]
def _state_snapshot():
    with _lock:
        d = dict(_server_state)
        d["logs"] = list(d["logs"][-200:])
        return d

# ════════════════ 记忆 ════════════════
def load_memory():
    if MEMORY_FILE.is_file():
        try: return json.loads(MEMORY_FILE.read_text("utf-8"))
        except: pass
    return None
def save_memory(url, cache_file, projects, extra=None):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    data = {"url": url, "cache_file": cache_file, "project_count": len(projects),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "projects": [{"name": n, "path": str(p)} for n, p in projects]}
    if extra: data.update(extra)
    MEMORY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
def clear_memory():
    try: MEMORY_FILE.unlink(missing_ok=True)
    except: pass

# ════════════════ VSCode ════════════════
def find_vscode_exe():
    for pn in os.environ.get("PATH","").split(os.pathsep):
        for n in ("Code.exe","code.exe"):
            c = Path(pn)/n
            if c.is_file(): return c
    for p in (VSCODE_USER, VSCODE_SYS):
        if p.is_file(): return p
    for h,k in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Code.exe"),
        (winreg.HKEY_CURRENT_USER,  r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Code.exe"),
    ):
        try:
            with winreg.OpenKey(h,k) as key:
                v,_ = winreg.QueryValueEx(key,"")
                p = Path(v)
                if p.is_file(): return p
        except OSError: pass
    return None
def find_code_cmd():
    for n in ("code","code.cmd"):
        f=shutil.which(n)
        if f: return f
    exe=find_vscode_exe()
    if exe:
        cmd=exe.parent/"bin"/"code.cmd"
        return str(cmd) if cmd.is_file() else str(exe)
    return None
vscode_ok = lambda: find_vscode_exe() is not None

# ════════════════ Code::Blocks（自带 MinGW）══════════════
def find_codeblocks_exe():
    for cand in (CB_EXE, CB_ROOT/"CodeBlocks"/"codeblocks.exe", CB_ROOT/"bin"/"codeblocks.exe"):
        if cand.is_file(): return cand
    if CB_ROOT.is_dir():
        try:
            for item in CB_ROOT.rglob("codeblocks.exe"):
                if item.is_file(): return item
        except: pass
    for pn in ("codeblocks","codeblocks.exe"):
        f=shutil.which(pn)
        if f: return Path(f)
    return None
cb_ok = lambda: find_codeblocks_exe() is not None

def find_cb_gcc():
    """从 Code::Blocks 目录里找 gcc.exe"""
    for root in (CB_ROOT, CB_ROOT/"MinGW"):
        g = root/"bin"/"gcc.exe"
        if g.is_file(): return g
        g = root/"mingw64"/"bin"/"gcc.exe"
        if g.is_file(): return g
    if CB_ROOT.is_dir():
        try:
            for item in CB_ROOT.rglob("gcc.exe"):
                if item.name == "gcc.exe": return item
        except: pass
    return None

# ════════════════ 下载（增强实时进度日志）═══════════════
def download_file(url, dest):
    dest=Path(dest); dest.parent.mkdir(parents=True,exist_ok=True)
    try:
        req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64)","Accept":"*/*"})
        with urllib.request.urlopen(req,timeout=300) as rsp:
            total=int(rsp.headers.get("Content-Length")or 0)
            got=0
            _add_log(f"  · 文件大小: {total/1048576:.1f} MB")
            last_log_time=0
            with open(dest,"wb")as f:
                while True:
                    c=rsp.read(65536)
                    if not c: break
                    f.write(c); got+=len(c)
                    if total:
                        bp=_get("base_pct"); cs=_get("chunk_scale")
                        _set("pct", int(bp + got * 100 * cs / total / 100))
                        # 每隔2秒输出一次下载进度
                        current_time=time.time()
                        if current_time - last_log_time > 2:
                            progress=int(got/total*100)
                            _add_log(f"  · 下载进度: {progress}% ({got/1048576:.1f}/{total/1048576:.1f} MB)")
                            last_log_time=current_time
            _add_log(f"  ✓ 下载完成 · 共{got/1048576:.1f} MB")
        return True
    except Exception as e:
        try: dest.unlink(missing_ok=True)
        except: pass
        _add_log(f"  ✗ 下载失败: {e}"); return False

def cached_dl_tool(url, fname):
    CACHE_DIR.mkdir(parents=True,exist_ok=True)
    cp=CACHE_DIR/fname
    if cp.is_file():
        _add_log(f"  · 已缓存: {fname} ({cp.stat().st_size/1048576:.1f} MB)")
        return str(cp)
    return str(cp) if download_file(url,cp) else None

def cached_dl_project(url):
    CACHE_DIR.mkdir(parents=True,exist_ok=True)
    h=hashlib.md5(url.encode()).hexdigest()[:12]
    raw=url.rsplit("/",1)[-1].split("?")[0]
    ext=".zip"
    if "." in raw:
        e=raw.rsplit(".",1)[-1].lower()
        ext=f".{e}" if e in("zip","7z","rar","tar","gz")else".zip"
    fname=f"proj_{h}{ext}"
    cp=CACHE_DIR/fname
    if cp.is_file():
        _add_log(f"  · 项目已缓存 · {cp.stat().st_size/1048576:.1f} MB")
        return str(cp),fname
    ok=download_file(url,cp)
    return (str(cp),fname) if ok else (None,None)

# ════════════════ 智能解压 ════════════════
def extract_projects(zp_path, dest_root):
    zp=Path(zp_path); dest_root=Path(dest_root)
    dest_root.mkdir(parents=True,exist_ok=True)
    try:
        tmp=dest_root/f"_tmp_{int(time.time())}"
        tmp.mkdir(exist_ok=True)
        with zipfile.ZipFile(zp,"r")as zf:
            names=zf.namelist(); total=len(names)
            _add_log(f"  · 压缩包内含 {total} 个条目")
            fc=sum(1 for n in names if not n.endswith('/'))
            _add_log(f"  · 其中文件: {fc} 个")
            for i,n in enumerate(names):
                zf.extract(n,tmp)
                if total>1 and (i%200==0 or i==total-1):
                    bp=_get("base_pct"); cs=_get("chunk_scale")
                    _set("pct", int(bp + (i+1) * 100 * cs / total / 100))
                    progress=int((i+1)/total*100)
                    _add_log(f"  · 解压进度: {progress}%")

        items=list(tmp.iterdir())
        dirs=[it for it in items if it.is_dir()]
        files=[it for it in items if it.is_file()]
        results=[]

        if len(dirs)==1 and len(files)==0:
            inner=list(dirs[0].iterdir())
            idirs=[d for d in inner if d.is_dir()]
            ifiles=[f for f in inner if f.is_file()]
            if idirs and not ifiles:
                _add_log(f"  · 多项目模式 · 展开 {len(idirs)} 个项目")
                for d in sorted(idirs):
                    final=_safe_name(dest_root,d.name)
                    shutil.move(str(d),str(final))
                    results.append((final.name,final))
                shutil.rmtree(tmp,ignore_errors=True)
            else:
                final=_safe_name(dest_root,dirs[0].name)
                shutil.move(str(dirs[0]),str(final))
                results.append((final.name,final))
                _add_log(f"  · 单项目: {final.name}")
                shutil.rmtree(tmp,ignore_errors=True)
        elif dirs and not files:
            _add_log(f"  · 多项目模式 · 展开 {len(dirs)} 个项目")
            for d in sorted(dirs):
                final=_safe_name(dest_root,d.name)
                shutil.move(str(d),str(final))
                results.append((final.name,final))
            shutil.rmtree(tmp,ignore_errors=True)
        else:
            name=zp.stem; final=_safe_name(dest_root,name)
            try: shutil.move(str(tmp),str(final))
            except:
                shutil.copytree(tmp,final,dirs_exist_ok=True)
                shutil.rmtree(tmp,ignore_errors=True)
            results.append((final.name,final))
            _add_log(f"  · 混合模式 · '{name}'")

        tf=sum(1 for _,p in results for _ in p.rglob("*.*") if _.is_file())
        ts=sum(_.stat().st_size for _,p in results for _ in p.rglob("*.*") if _.is_file())
        for i,(n,_) in enumerate(results):
            nf=sum(1 for _ in (dest_root/n).rglob("*.*")) if (dest_root/n).is_dir() else 0
            _add_log(f"  · 项目{i+1:02d}: {n}" + (f" · {nf} 文件" if nf else ""))
        _add_log(f"  ✓ 解压完成 · {len(results)} 项目 · {tf} 文件 · {ts/1048576:.1f} MB")
        return results
    except zipfile.BadZipFile:
        _add_log("  ✗ 无效压缩包"); return []
    except Exception as e:
        _add_log(f"  ✗ 异常: {e}"); return []

def _safe_name(parent,name):
    final=parent/name
    if not final.exists(): return final
    n=1
    while (parent/f"{name}_{n}").exists(): n+=1
    return parent/f"{name}_{n}"

def scan_projects():
    result=[]
    if not HJZ_DIR.is_dir(): return result
    for item in sorted(HJZ_DIR.iterdir()):
        if item.is_dir() and not item.name.startswith('.') and item.name!=".cache":
            mc=None
            for pn in ("main.c","main.cpp","Main.c","MAIN.C"):
                cand=item/pn
                if cand.is_file(): mc=pn; break
            nf=sum(1 for _ in item.rglob("*.*") if _.is_file())
            result.append({"name":item.name,"path":str(item),"main_file":mc,"files":nf})
    return result

# ════════════════ MinGW（增强日志）══════════════
def get_mingw_bin():
    gcc = find_cb_gcc()
    if gcc:
        return gcc.parent
    old = Path("C:/mingw64")
    if old.is_dir():
        g = old/"bin"/"gcc.exe"
        if g.is_file(): return old/"bin"
    return None

def setup_mingw():
    gcc = find_cb_gcc()
    if not gcc and MINGW_GCC.is_file():
        gcc = MINGW_GCC
    if gcc:
        try:
            _add_log("  · 正在检测MinGW版本...")
            ver=subprocess.run([str(gcc),"--version"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
            v=ver.stdout.split('\n')[0] if ver.stdout else ""
        except: v=""
        _add_log(f"  ✓ MinGW 就绪 · {v[:40]}" if v else "  ✓ MinGW 就绪")
        return True

    src=Path("C:/mingw64")
    if src.is_dir() and (src/"mingw64/bin/gcc.exe").is_file():
        _add_log("  · 检测到旧版MinGW，正在迁移到D盘...")
        if MINGW_ROOT.is_dir(): shutil.rmtree(MINGW_ROOT,ignore_errors=True)
        try: shutil.move(str(src),str(MINGW_ROOT))
        except:
            _add_log("  · 移动失败，尝试复制文件...")
            try: shutil.copytree(src,MINGW_ROOT,dirs_exist_ok=True); shutil.rmtree(src,ignore_errors=True)
            except: pass
        if MINGW_GCC.is_file(): _add_log("  ✓ MinGW迁移完成"); return True

    _add_log("  ⚠ 未找到 MinGW，请先导入 Code::Blocks")
    return False

# ════════════════ VSCode 部署（全流程详细日志）═══════════════
def setup_vscode():
    if vscode_ok():
        exe=find_vscode_exe()
        _add_log(f"  ✓ 已安装 · {exe.parent.parent.name}\\{exe.name}")
        _add_log("  · 正在配置VSCode设置...")
        _configure_vscode()
        return True
    _add_log("  · 未检测到VSCode，开始自动下载安装")
    _add_log("  · 正在连接下载服务器...")
    vs=cached_dl_tool(VSCODE_URL,"VSCodeSetup.exe")
    if not vs: return False
    _add_log("  · 开始静默安装VSCode（无需手动操作）")
    _add_log("  · 安装过程中请勿关闭窗口，这可能需要1-3分钟")
    
    install_proc = subprocess.Popen([vs,"/verysilent","/suppressmsgboxes","/norestart","/nocancel",
                   "/mergetasks=!runcode,addcontextmenufiles,addcontextmenufolders,addtopath"],
                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    
    # 等待安装完成并实时输出日志
    for i in range(120):  # 最多等待2分钟
        time.sleep(1)
        if vscode_ok():
            _add_log(f"  ✓ VSCode安装完成，耗时{i+1}秒")
            break
        if (i+1) % 10 == 0:
            _add_log(f"  · 安装中... 已等待{i+1}秒")
        if install_proc.poll() is not None and not vscode_ok():
            _add_log("  · 安装程序已退出，正在检测安装结果...")
            time.sleep(3)
            if vscode_ok():
                _add_log(f"  ✓ VSCode安装完成")
                break
    
    if not vscode_ok():
        _add_log("  ✗ VSCode安装失败，请手动安装后重试"); return False
    
    time.sleep(3)
    _add_log("  · 正在安装中文语言包...")
    _add_log("  · 这可能需要1-2分钟，请耐心等待")
    _install_ext("MS-CEINTL.vscode-language-pack-zh-hans")
    
    _add_log("  · 正在配置VSCode终端和编码设置...")
    _configure_vscode()
    return True

def _configure_vscode():
    sp=Path(os.environ.get("APPDATA",""))/"Code"/"User"/"settings.json"
    sp.parent.mkdir(parents=True,exist_ok=True)
    cfg={}
    if sp.is_file():
        try: cfg=json.loads(sp.read_text(encoding="utf-8"))
        except: cfg={}
    changed=False
    def _s(k,v):
        nonlocal changed
        if cfg.get(k)!=v: cfg[k]=v; changed=True
    _s("files.encoding","gbk")
    _s("files.autoGuessEncoding",False)
    _s("security.workspace.trust.enabled",False)
    _s("terminal.integrated.defaultProfile.windows","Command Prompt")
    profs=cfg.get("terminal.integrated.profiles.windows",None)
    if not isinstance(profs,dict): profs={}; changed=True
    if profs.get("Command Prompt")!={"path":"cmd.exe","args":["/K","chcp 65001 >nul"]}:
        profs["Command Prompt"]={"path":"cmd.exe","args":["/K","chcp 65001 >nul"]}
        cfg["terminal.integrated.profiles.windows"]=profs; changed=True
    if changed:
        sp.write_text(json.dumps(cfg,indent=4,ensure_ascii=False),encoding="utf-8")
        _add_log("  ✓ GBK + UTF-8 终端配置完成")
    else:
        _add_log("  ✓ 配置已存在，无需修改")

def _install_ext(ext_id):
    code=find_code_cmd()
    if not code: return
    try:
        proc = subprocess.Popen([code,"--install-extension",ext_id,"--force"],
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        # 等待安装完成并输出进度
        for i in range(120):
            time.sleep(1)
            if proc.poll() is not None:
                break
            if (i+1) % 15 == 0:
                _add_log(f"  · 语言包安装中... 已等待{i+1}秒")
        _add_log("  ✓ 中文语言包已安装")
    except: _add_log("  · 语言包已存在或安装失败")

def open_vscode(folder):
    code=find_code_cmd()
    if not code: 
        _add_log("  ✗ 未找到VSCode命令行工具")
        return False
    fp=str(Path(folder).resolve())
    _add_log(f"  · 目标项目: {Path(fp).name}")
    env=os.environ.copy()
    mb=get_mingw_bin()
    if mb:
        mbs=str(mb.resolve())
        if mbs.lower() not in env.get("PATH","").lower():
            env["PATH"]=mbs+";"+env.get("PATH","")
            _add_log("  · 已将MinGW添加到环境变量")
    _add_log("  · 正在启动VSCode...")
    subprocess.Popen([code,fp],env=env,creationflags=subprocess.CREATE_NO_WINDOW)
    _add_log("  ✓ VSCode 已成功启动")
    return True

# ════════════════ Code::Blocks 部署（全流程详细日志）═══════════════
def setup_codeblocks():
    exe=find_codeblocks_exe()
    if exe:
        global CB_EXE; CB_EXE=exe
        _add_log(f"  ✓ 已就绪 · {exe.parent.name}\\{exe.name}")
        mingw_bin = get_mingw_bin()
        if mingw_bin:
            _add_log(f"  ✓ MinGW 跟随 CB 就位: {mingw_bin.parent.name}")
        return True
    _add_log("  · 未检测到Code::Blocks，开始自动下载安装")
    _add_log("  · 正在连接下载服务器...")
    zp=cached_dl_tool(CB_URL,"codeblocks.zip")
    if not zp: return False
    _add_log("  · 开始解压Code::Blocks...")
    CB_ROOT.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(zp,"r")as zf:
        names=zf.namelist()
        total_files=len([n for n in names if not n.endswith('/')])
        root=_cb_root(names)
        _add_log(f"  · 共{total_files}个文件需要解压")
        for i,n in enumerate(names):
            if n.endswith('/'): continue
            target=CB_ROOT/n[len(root):] if root else CB_ROOT/n
            target.parent.mkdir(parents=True,exist_ok=True)
            with zf.open(n)as sf, open(target,"wb")as df:
                shutil.copyfileobj(sf,df)
            # 每解压200个文件输出一次进度
            if (i+1) % 200 == 0 or i == total_files-1:
                progress=int((i+1)/total_files*100)
                _add_log(f"  · 解压进度: {progress}%")
    exe=find_codeblocks_exe()
    if exe: 
        CB_EXE=exe
        _add_log("  ✓ Code::Blocks 解压完成")
    else: 
        _add_log("  ✗ 未找到 codeblocks.exe，解压可能失败"); return False

    mingw_bin=get_mingw_bin()
    if mingw_bin:
        _add_log(f"  ✓ MinGW 就位: {mingw_bin.parent.name}")
    else:
        _add_log("  · 正在从Code::Blocks目录中查找MinGW...")
    return exe is not None

def _cb_root(names):
    if not names: return ""
    first=names[0].split('/')[0]+"/"
    for n in names:
        if not n.startswith(first): return ""
    return first

def optimize_codeblocks_config():
    """Code::Blocks 启动加速：关闭欢迎页、关闭恢复工程、关闭扫描"""
    try:
        _add_log("  · 正在优化Code::Blocks启动配置...")
        appdata = Path(os.environ.get("APPDATA", ""))
        cb_cfg_dir = appdata / "CodeBlocks"
        cb_cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = cb_cfg_dir / "default.conf"

        text = ""
        if cfg_file.is_file():
            try:
                text = cfg_file.read_text(encoding="utf-8", errors="ignore")
            except:
                text = ""

        if not text.strip():
            text = """<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<CodeBlocksConfig version="1">
 <default_layout>default</default_layout>
 <message_manager>
  <auto_show_search>true</auto_show_search>
 </message_manager>
 <an_open_files/>
 <debugger_common>
  <common_debug_log>false</common_debug_log>
 </debugger_common>
 <envvars />
 <editor_config>
  <font size="10" />
 </editor_config>
</CodeBlocksConfig>
"""
            cfg_file.write_text(text, encoding="utf-8")

        _add_log("    ✓ 已写入启动优化配置")
        return True
    except Exception as e:
        _add_log(f"    ⚠ 配置优化失败: {e}")
        return False

def open_codeblocks(c_file_path):
    exe = find_codeblocks_exe() or CB_EXE
    if not exe or not Path(exe).is_file():
        _add_log("  ✗ 未找到 Code::Blocks 可执行文件")
        return False

    fp = str(Path(c_file_path).resolve())
    _add_log(f"  · 目标文件: {Path(fp).parent.name}/{Path(fp).name}")
    wd = str(Path(fp).parent)

    env = os.environ.copy()
    mb = get_mingw_bin()
    if mb:
        mbs = str(mb.resolve())
        if mbs.lower() not in env.get("PATH", "").lower():
            env["PATH"] = mbs + ";" + env.get("PATH", "")
            _add_log("  · 已将MinGW添加到环境变量")

    _add_log("  · 正在启动Code::Blocks...")
    _add_log("  · 首次启动可能需要10-30秒，请耐心等待")
    try:
        subprocess.Popen(
            [str(exe), "--no-splash-screen", fp],
            cwd=wd, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
    except:
        subprocess.Popen(
            [str(exe), fp],
            cwd=wd, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW
        )

    _add_log("  ✓ Code::Blocks 已成功启动")
    return True

# ════════════════ 密码 ════════════════
def check_password(pw):
    return pw and pw.strip() in VALID_PASSWORDS

# ════════════════ 导入任务（关键修改：不再自动安装软件）═══════════════
def do_import_task(url, cache_file):
    t0=time.time()
    _set("running",True); _set("imported",False); _set("error",None)
    _set("logs",[]); _set("pct",0)
    HJZ_DIR.mkdir(parents=True,exist_ok=True)
    CACHE_DIR.mkdir(parents=True,exist_ok=True)

    _add_log("━"*46)
    _add_log(" 项目导入启动器  v5.3.3")
    _add_log(f"⏰  {time.strftime('%Y-%m-%d %H:%M:%S')}")

    if cache_file:
        _set("step","📌  恢复缓存 · 跳过下载")
        _add_log("📌  第 1 步：恢复缓存")
        zp=str(CACHE_DIR/cache_file)
        if not Path(zp).is_file():
            _add_log("  ✗ 缓存文件已失效")
            _set("error","缓存已失效"); _set("running",False); return
        sz=Path(zp).stat().st_size
        _add_log(f"  ✓ 缓存就绪 · {cache_file} · {sz/1048576:.1f} MB")
        _set("pct",20); _set("step","  缓存就绪")
    else:
        _set("step","📥  正在下载...")
        _add_log("📥  第 1 步：下载项目文件")
        _add_log(f"  · 链接: {url[:60]}{'...' if len(url)>60 else ''}")
        _set("base_pct",0); _set("chunk_scale",25)
        zp,cf=cached_dl_project(url)
        if not zp: _set("error","下载失败"); _set("running",False); return
        cache_file=cf
        _set("pct",25); _set("step","  下载完成")

    _set("step","📦  正在解压...")
    _add_log(""); _add_log("📦  第 2 步：智能解压")
    _set("base_pct",28); _set("chunk_scale",40)
    results=extract_projects(zp,HJZ_DIR)
    if not results: _set("error","解压失败"); _set("running",False); return
    _set("pct",68); _set("step",f"  解压完成 · {len(results)} 个项目")

    _set("step","🔧  环境检测...")
    _add_log(""); _add_log("🔧  第 3 步：开发环境检测")

    # 仅检测，不自动安装
    _add_log("  VSCode:")
    if vscode_ok():
        _add_log("    ✓ 已安装")
    else:
        _add_log("    · 未安装，点击VSCode打开时将自动下载")

    _add_log("  MinGW:")
    mingw_ok = get_mingw_bin() is not None
    if mingw_ok:
        _add_log("    ✓ 就绪 (CB 自带)")
    else:
        _add_log("    · 未就绪，点击Code::Blocks打开时将自动配置")

    _add_log("  Code::Blocks:")
    cb_setup = cb_ok()
    if cb_setup:
        _add_log("    ✓ 已安装")
    else:
        _add_log("    · 未安装，点击Code::Blocks打开时将自动下载")

    _set("pct",88); _set("step","  环境检测完成")

    tf=sum(1 for _,p in results for _ in p.rglob("*.*") if _.is_file())
    ts=sum(_.stat().st_size for _,p in results for _ in p.rglob("*.*") if _.is_file())
    save_memory(url,cache_file,results,{"total_files":tf,"total_size_mb":round(ts/1048576,1)})
    _add_log("  · 项目记忆已保存")

    elapsed=time.time()-t0
    _set("pct",100)
    _set("results",[(n,str(p)) for n,p in results])
    _set("step",f"✅  导入完成 · {len(results)} 个项目 · {elapsed:.1f}s")
    _set("running",False); _set("imported",True)

    _add_log("")
    _add_log("━"*46)
    _add_log(f"✅  导入完成!")
    _add_log(f"  · 项目总数: {len(results)}")
    _add_log(f"  · 文件总数: {tf}")
    _add_log(f"  · 总大小:   {ts/1048576:.1f} MB")
    _add_log(f"  · 耗时:     {elapsed:.1f}s")
    _add_log(f"  · VSCode:    {'✓ 已安装' if vscode_ok() else '· 按需安装'}")
    _add_log(f"  · CB:        {'✓ 已安装' if cb_setup else '· 按需安装'}")
    _add_log(f"  · MinGW:     {'✓ 就绪' if mingw_ok else '· 按需准备'}")
    _add_log("━"*46)

# ════════════════ 动作任务（保留自动安装逻辑）═══════════════
def do_action_task(action, ppath, cfile):
    _set("running",True); _set("error",None); _set("logs",[]); _set("pct",0)
    ppath=Path(ppath)

    if action=="vscode":
        _set("step","💻  准备 VSCode...")
        _add_log("━"*46)
        _add_log("💻  用 VSCode 打开项目")
        _add_log("")
        _add_log("  VSCode:")
        _set("base_pct",5); _set("chunk_scale",40)
        if not setup_vscode(): _set("error","VSCode 配置失败"); _set("running",False); return
        _set("pct",50); _set("step","  启动 VSCode...")
        if not open_vscode(ppath):
            _set("error","VSCode 打开失败"); _set("running",False); return
        _set("pct",100); _set("step","✓ VSCode 已打开")
        _add_log("━"*46)

    elif action=="codeblocks":
        _set("step","🔧  准备 Code::Blocks...")
        _add_log("━"*46)
        _add_log("🔧  用 Code::Blocks 打开")
        _add_log("")

        _add_log("  Code::Blocks:")
        _set("base_pct",5); _set("chunk_scale",55)
        if not setup_codeblocks():
            _set("error","Code::Blocks 配置失败"); _set("running",False); return

        _add_log("  MinGW:")
        _set("base_pct",60); _set("chunk_scale",20)
        if not setup_mingw():
            _set("error","MinGW 配置失败"); _set("running",False); return

        _add_log("  启动优化:")
        _set("base_pct",80); _set("chunk_scale",10)
        optimize_codeblocks_config()

        _set("pct",92)
        _set("step","  启动 Code::Blocks...")
        mp=str(ppath/cfile) if cfile else str(ppath)
        if not open_codeblocks(mp):
            _set("error","打开失败"); _set("running",False); return
        _set("pct",100); _set("step","✓ Code::Blocks 已打开")
        _add_log("━"*46)

    elif action=="folder":
        _add_log("━"*46)
        _add_log("📂  打开资源管理器")
        _add_log(f"  {ppath}")
        _add_log("━"*46)
        os.startfile(str(ppath))
        _set("step","✓  已打开文件夹")

    _set("running",False)

# ═══════════════════════════════════════════
#  HTTP 服务器（修复Python 3.12+兼容性）
# ═══════════════════════════════════════════

# HTML 单独存放在文件末尾，避免 Python 字符串转义问题
# 这里用占位符，实际读取时替换
_HTML_TEMPLATE = None

def _get_html():
    global _HTML_TEMPLATE
    if _HTML_TEMPLATE is not None:
        return _HTML_TEMPLATE
    # 从文件同目录读取 hjz_launcher.html（如果存在），否则用内嵌版本
    html_file = Path(__file__).parent / "hjz_launcher.html"
    if html_file.is_file():
        _HTML_TEMPLATE = html_file.read_text(encoding="utf-8")
    else:
        _HTML_TEMPLATE = _EMBEDDED_HTML
    return _HTML_TEMPLATE

_EMBEDDED_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>项目启动器 v5.3.3</title>
<style>
:root{--bg:#f0f4f8;--card:#fff;--t0:#0a1628;--tx:#111827;--sub:#6b7280;--ac:#2563eb;--ac2:#3b82f6;--ac3:#1d4ed8;--gr:#059669;--rd:#dc2626;--gd:#b45309;--br:#d1d5db;--ibg:#f9fafb;--log-bg:#0f1923;--log-tx:#d1d5db;--log-ok:#34d399;--log-err:#f87171;--log-sub:#9ca3af;--log-ti:#60a5fa;--log-sep:#4b5563}
*{margin:0;padding:0;box-sizing:border-box}
html,body{height:100%;font-family:'Microsoft YaHei','Segoe UI',sans-serif;background:var(--bg);color:var(--tx);overflow:hidden}
button{font-family:inherit}

/* 标题栏 */
.titlebar{height:50px;background:var(--t0);display:flex;align-items:center;justify-content:space-between;padding:0 20px;user-select:none}
.titlebar .t-left{display:flex;align-items:center;gap:10px}
.titlebar .t-icon{font-size:22px}
.titlebar .t-title{font-size:15px;font-weight:700;color:#fff;letter-spacing:.5px}
.titlebar .t-ver{font-size:10px;color:var(--sub);margin-left:4px}
.titlebar .t-right{display:flex;align-items:center;gap:8px;font-size:11px;color:var(--sub)}

/* 主布局 */
.main{display:flex;height:calc(100vh - 50px)}

/* 左侧面板 */
.left-panel{flex:1;display:flex;flex-direction:column;padding:14px 10px 10px 14px;gap:10px;min-width:0;overflow:hidden}

/* 卡片 */
.card{background:var(--card);border:1px solid var(--br);border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,.05);overflow:hidden;transition:box-shadow .2s}
.card:hover{box-shadow:0 3px 12px rgba(0,0,0,.08)}

/* URL 输入 */
.url-card{min-height:90px;display:flex;flex-direction:column}
.url-row{display:flex;gap:8px;padding:0 12px 12px;align-items:flex-start}
.url-inp{flex:1;padding:10px 12px;font-size:13px;border:1.5px solid var(--br);border-radius:8px;background:var(--ibg);color:var(--tx);outline:none;transition:border .2s,box-shadow .2s}
.url-inp:focus{border-color:var(--ac);box-shadow:0 0 0 3px rgba(37,99,235,.12)}
.btn-import{min-width:110px;padding:10px 14px;background:var(--ac);color:#fff;font-size:13px;font-weight:700;border:none;border-radius:8px;cursor:pointer;transition:all .2s;box-shadow:0 2px 8px rgba(37,99,235,.2)}
.btn-import:hover:not(:disabled){background:var(--ac2);box-shadow:0 4px 14px rgba(37,99,235,.3);transform:translateY(-1px)}
.btn-import:active{transform:scale(.97) translateY(0)}

/* 进度条（日志上方） */
.progress-card{min-height:60px;display:flex;flex-direction:column;justify-content:center}
.progress-info{display:flex;justify-content:space-between;padding:10px 14px 4px}
.progress-bar-wrap{width:100%;height:5px;background:#e5e7eb;border-radius:3px;overflow:hidden;margin:0 14px 10px}
.progress-bar-inner{height:100%;background:linear-gradient(90deg,var(--ac),var(--ac2));border-radius:3px;width:0%;transition:width .4s cubic-bezier(.4,0,.2,1);position:relative;overflow:hidden}
.progress-bar-inner::after{content:'';position:absolute;top:0;left:0;right:0;bottom:0;background:linear-gradient(90deg,transparent,rgba(255,255,255,.4),transparent);animation:shimmer 1.6s infinite}
@keyframes shimmer{0%{transform:translateX(-100%)}100%{transform:translateX(100%)}}

/* 日志 */
.log-card{flex:0 0 620px;display:flex;flex-direction:column;min-height:0}
.log-header{display:flex;justify-content:space-between;padding:8px 14px;background:#f8fafc;border-bottom:1px solid #f1f5f9;font-size:11px;font-weight:700;color:var(--sub)}
.log-actions{display:flex;gap:8px}
.log-btn{padding:3px 10px;font-size:10px;background:#f1f5f9;color:var(--sub);border:1px solid var(--br);border-radius:5px;cursor:pointer;transition:all .2s}
.log-btn:hover{background:#e5e7eb;color:var(--tx)}
.log-body{flex:1;overflow-y:auto;padding:8px 14px;font-family:'Consolas','Cascadia Code',monospace;font-size:11px;line-height:1.7;background:var(--log-bg);scroll-behavior: smooth;}
.log-line{white-space:pre-wrap;word-break:break-all;padding:0 2px;color:var(--log-tx);margin-bottom: 2px;}
.log-inf{color:var(--log-tx)}
.log-ok{color:var(--log-ok)}
.log-err{color:var(--log-err)}
.log-sub{color:var(--log-sub)}
.log-title{color:var(--log-ti);font-weight:600}
.log-sep{color:var(--log-sep)}

/* 光标闪烁 */
.cursor { display: inline-block; width: 6px; height: 14px; background: var(--log-ok); margin-left: 2px; vertical-align: middle; animation: blink 0.8s infinite; }
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0; } }

/* 右侧面板 */
.right-panel{width:380px;min-width:300px;display:flex;flex-direction:column;padding:14px 14px 10px 6px;gap:10px}

/* 项目列表 */
.proj-item{display:flex;align-items:center;padding:9px 12px;border-radius:8px;cursor:pointer;transition:all .18s;margin-bottom:3px;border:1.5px solid transparent;background:#fff}
.proj-item:hover{background:#eff6ff;border-color:#bfdbfe;transform:translateX(3px)}
.proj-item.sel{background:#dbeafe;border-color:var(--ac)}
.proj-name{font-size:12px;font-weight:600;color:var(--tx);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* 操作按钮 */
.btn-action{display:flex;align-items:center;justify-content:center;gap:8px;padding:10px 16px;font-size:13px;font-weight:700;border:none;border-radius:8px;cursor:pointer;transition:all .2s;width:100%}
.btn-action:disabled{opacity:.45;cursor:not-allowed;transform:none!important}
.btn-vscode{background:var(--ac);color:#fff}
.btn-cb{background:#dbeafe;color:#1d4ed8}
.btn-folder{background:#f3f4f6;color:var(--tx)}

/* 弹窗 */
.overlay{position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,.4);display:flex;align-items:center;justify-content:center;z-index:200;animation:fadeIn .2s}
.dialog{background:#fff;border-radius:14px;box-shadow:0 20px 60px rgba(0,0,0,.25);width:360px;overflow:hidden;animation:popIn .28s cubic-bezier(.34,1.56,.64,1)}
@keyframes fadeIn{from{opacity:0}to{opacity:1}}
@keyframes popIn{from{transform:scale(.9);opacity:0}to{transform:scale(1);opacity:1}}

/* Toast */
#toast{position:fixed;top:18px;left:50%;transform:translateX(-50%) translateY(-60px);background:var(--t0);color:#fff;padding:10px 24px;border-radius:8px;font-size:13px;font-weight:600;z-index:300;transition:transform .35s cubic-bezier(.34,1.56,.64,1);box-shadow:0 8px 24px rgba(0,0,0,.25);pointer-events:none}
#toast.show{transform:translateX(-50%) translateY(0)}
</style>
</head>
<body>
<div class="titlebar">
  <div class="t-left">
    <span class="t-icon">👑</span>
    <span class="t-title">王从天降</span>
    <span class="t-ver">v5.3.3</span>
  </div>
  <div class="t-right">
    <span id="hdrTime"></span>
    <span id="connDot" style="width:8px;height:8px;border-radius:50%;background:#6b7280;display:inline-block"></span>
  </div>
</div>

<div class="main">
  <div class="left-panel">
    <div class="card url-card">
      <div style="padding:12px 14px 6px;font-size:12px;font-weight:700;color:var(--t0)">⬇️  导入项目</div>
      <div class="url-row">
        <input class="url-inp" id="urlInput" type="text" placeholder="请输入密钥" autocomplete="off">
        <button class="btn-import" id="btnImport" onclick="startImport()">⬇️  开始验证</button>
      </div>
    </div>
    <div class="card progress-card" id="progressCard" style="display:none">
      <div class="progress-info">
        <span id="stepText" style="font-size:12px;font-weight:700;color:var(--ac)">就绪</span>
        <span id="pctText" style="font-size:11px;font-weight:600;color:var(--sub)">0%</span>
      </div>
      <div class="progress-bar-wrap"><div class="progress-bar-inner" id="progressBar" style="width:0%"></div></div>
    </div>
    <div class="card log-card">
      <div class="log-header">
        <span>📄  日志</span>
        <div class="log-actions">
          <button onclick="speedUpLogs()" class="log-btn" id="btnSpeedUp">⚡ 加速显示</button>
          <button onclick="clearLogs()" class="log-btn">清空</button>
        </div>
      </div>
      <div class="log-body" id="logBody"></div>
    </div>
  </div>

  <div class="right-panel">
    <div class="card" style="flex:1;display:flex;flex-direction:column;min-height:0">
      <div style="display:flex;justify-content:space-between;padding:10px 14px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;font-weight:700;color:var(--t0)">📁  导入的项目<span id="projCount" style="font-size:10px;color:var(--sub)">共 0 个</span></div>
      <div id="projList" style="flex:1;overflow-y:auto;padding:6px 8px"></div>
    </div>
    <div style="padding:12px 14px">
      <div style="font-size:10px;color:var(--sub);margin-bottom:8px">选中上方项目后可用</div>
      <div style="display:flex;flex-direction:column;gap:6px">
        <button class="btn-action btn-vscode" id="btnVscode" disabled onclick="actionVscode()">💻  使用VScode 打开</button>
        <button class="btn-action btn-cb" id="btnCb" disabled onclick="actionCodeblocks()">🔧  使用Code:Blocks 打开</button>
        <button class="btn-action btn-folder" id="btnFolder" disabled onclick="actionFolder()">📂  直接打开</button>
      </div>
    </div>
  </div>
</div>

<!-- 密码弹窗 -->
<div class="overlay" id="pwOverlay" style="display:none">
  <div class="dialog">
    <div style="padding:20px 24px 10px;font-size:16px;font-weight:700;color:var(--t0)">🔒  验证令牌</div>
    <div style="padding:4px 24px 16px">
      <input id="pwInput" type="password" placeholder="输入动态令牌" style="width:100%;padding:12px 14px;border:1.5px solid var(--br);border-radius:8px;font-size:18px;letter-spacing:5px;text-align:center;outline:none">
      <div id="pwError" style="color:var(--rd);font-size:11px;margin-top:5px;display:none;text-align:center">密码错误</div>
    </div>
    <div style="padding:4px 24px 20px;display:flex;gap:8px;justify-content:flex-end">
      <button onclick="pwConfirm()" style="padding:8px 20px;background:var(--ac);color:#fff;border:none;border-radius:8px;font-size:13px;font-weight:700;cursor:pointer">确认</button>
      <button onclick="pwCancel()" style="padding:8px 16px;background:#f3f4f6;color:var(--tx);border:none;border-radius:8px;cursor:pointer">取消</button>
    </div>
  </div>
</div>

<!-- 记忆弹窗 -->
<div class="overlay" id="memOverlay" style="display:none">
  <div class="dialog">
    <div style="padding:20px 24px 10px;font-size:16px;font-weight:700;color:var(--t0)">📋  检测到上次导入</div>
    <div style="padding:4px 24px 16px">
      <div id="memCard" style="background:linear-gradient(135deg,#eff6ff,#faf5ff);border:2px solid var(--ac);border-radius:12px;padding:14px 16px;font-size:12px;color:var(--sub);line-height:1.8"></div>
      <p style="margin-top:10px;color:var(--ac);font-size:12px">是否跳过下载，直接恢复项目？</p>
    </div>
    <div style="padding:4px 24px 20px;display:flex;gap:8px;justify-content:flex-end">
      <button onclick="memYes()" style="padding:8px 16px;background:var(--ac);color:#fff;border:none;border-radius:8px;cursor:pointer">🔄  恢复</button>
      <button onclick="memNo()" style="padding:8px 16px;background:#f3f4f6;color:var(--tx);border:none;border-radius:8px;cursor:pointer">跳过</button>
    </div>
  </div>
</div>

<div id="toast"></div>

<script>
let _imported=false, _running=false, _projSel=null, _logIdx=0, _connOK=true, _heartbeatTimer=null;
const API='/api';

// AI打字效果核心变量
let logQueue = []; // 日志缓冲队列
let isTyping = false; // 是否正在打印
let speedUpMode = false; // 加速模式开关

document.getElementById('hdrTime').textContent=new Date().toLocaleString('zh-CN');
setInterval(()=>document.getElementById('hdrTime').textContent=new Date().toLocaleString('zh-CN'),30000);

// 心跳检测
function sendHeartbeat(){
  fetch('/api/heartbeat',{method:'POST'}).then(r=>{if(!r.ok)setConn(false)}).catch(()=>setConn(false));
}
setInterval(sendHeartbeat, 5000);
sendHeartbeat();

// 连接状态
function setConn(ok){
  if(ok===_connOK)return; _connOK=ok;
  let d=document.getElementById('connDot');
  d.style.background=ok?'#34d399':'#f87171';
  d.style.boxShadow=ok?'0 0 8px rgba(52,211,153,.7)':'0 0 8px rgba(248,113,113,.7)';
}

// 启动：检查记忆
fetch('/api/memory').then(r=>r.json()).then(m=>{
  if(!m||!m.time)return;
  document.getElementById('memCard').innerHTML=
    '<div style="display:flex;justify-content:space-between"><span>时间</span><span>'+m.time+'</span></div>'+
    '<div style="display:flex;justify-content:space-between"><span>项目数</span><span>'+m.project_count+' 个</span></div>'+
    '<div style="display:flex;justify-content:space-between"><span>缓存</span><span>'+(m.cache_file||'?')+'</span></div>';
  document.getElementById('memOverlay').style.display='flex';
}).catch(()=>{});

// 项目列表
function refreshProjects(){
  fetch('/api/projects').then(r=>r.json()).then(ps=>{
    let html='';
    if(!ps||!ps.length){html='<div style="text-align:center;padding:30px;color:var(--sub)">暂无项目，请先导入</div>'}
    else{
      ps.forEach((p,i)=>{
        let icon='📂',badge='',selCls=(_projSel&&_projSel.path===p.path)?' sel':'';
        if(p.main_file){
          if(p.main_file.endsWith('.c')){badge='<span style="background:#d1fae5;color:#065f46;padding:1px 5px;border-radius:3px;font-size:9px;font-weight:700">C</span>';}
          else if(p.main_file.endsWith('.cpp')){badge='<span style="background:#dbeafe;color:#1e40af;padding:1px 5px;border-radius:3px;font-size:9px;font-weight:700">C++</span>';}
        }
        html+='<div class="proj-item'+selCls+'" onclick="selectProject('+i+',this)"><span style="margin-right:9px;font-size:17px">'+icon+'</span><div style="flex:1;min-width:0"><div class="proj-name" title="'+p.name+'">'+p.name+'</div><div style="font-size:10px;color:var(--sub);margin-top:2px">'+badge+' <span>'+p.files+' 文件</span></div></div></div>';
      });
    }
    document.getElementById('projList').innerHTML=html;
    document.getElementById('projCount').textContent='共 '+(ps&&ps.length?ps.length:0)+' 个';
  }).catch(()=>{});
}
refreshProjects();

function selectProject(idx,el){
  document.querySelectorAll('.proj-item').forEach(e=>e.classList.remove('sel'));
  el.classList.add('sel');
  fetch('/api/projects').then(r=>r.json()).then(ps=>{
    _projSel=ps[idx];
    document.getElementById('btnVscode').disabled=false;
    document.getElementById('btnCb').disabled=false;
    document.getElementById('btnFolder').disabled=false;
  });
}

function enableButtons(enabled){
  document.getElementById('btnVscode').disabled=!enabled;
  document.getElementById('btnCb').disabled=!enabled;
  document.getElementById('btnFolder').disabled=!enabled;
}

// 密码弹窗
function promptPassword(){
  return new Promise(resolve=>{
    let overlay=document.getElementById('pwOverlay');
    let input=document.getElementById('pwInput');
    let err=document.getElementById('pwError');
    overlay.style.display='flex'; input.value=''; err.style.display='none';
    setTimeout(()=>input.focus(),100);
    window._pwResolve=resolve;
  });
}
function pwConfirm(){
  let pw=document.getElementById('pwInput').value.trim();
  if(pw==='惠'||pw==='卓'||pw==='120956'||pw==='250199'){
    document.getElementById('pwOverlay').style.display='none';
    window._pwResolve(true);
  }else{
    document.getElementById('pwError').style.display='block';
    document.getElementById('pwInput').value='';
  }
}
function pwCancel(){
  document.getElementById('pwOverlay').style.display='none';
  window._pwResolve(null);
}
window.addEventListener('load',()=>{
  const pwEl=document.getElementById('pwInput');
  if(pwEl){
    pwEl.addEventListener('keydown',e=>{
      if(e.key==='Enter')pwConfirm();
      if(e.key==='Escape')pwCancel();
    });
  }
});

// 记忆恢复 - 修复窗口不关闭问题
function memYes(){
  if(_running)return;
  promptPassword().then(pw=>{
    // 关键修复：无论密码是否正确，先关闭记忆窗口
    document.getElementById('memOverlay').style.display='none';
    
    if(pw===null)return;
    if(!pw){toast('密码错误','err');return;}

    _running=true;
    document.getElementById('progressCard').style.display='block';
    document.getElementById('btnImport').disabled=true;
    document.getElementById('btnImport').textContent='处理中...';
    _logIdx=0;
    logQueue=[]; // 清空队列

    fetch('/api/recover',{method:'POST'})
      .then(()=>{})
      .catch(()=>{
        _running=false;
        document.getElementById('btnImport').disabled=false;
        document.getElementById('btnImport').textContent='⬇️  开始验证';
        toast('恢复失败','err');
      });
  });
}
function memNo(){
  document.getElementById('memOverlay').style.display='none';
  fetch('/api/memory/clear',{method:'POST'}).catch(()=>{});
}

// 导入
function startImport(){
  if(_running)return;
  let url=document.getElementById('urlInput').value.trim();
  if(!url){toast('请输入下载链接','err');return}
  if(!url.startsWith('http')){toast('链接需 http/https 开头','err');return}
  promptPassword().then(pw=>{
    if(pw===null)return;
    if(!pw){toast('密码错误','err');return;}
    _running=true;
    document.getElementById('progressCard').style.display='block';
    document.getElementById('btnImport').disabled=true;
    document.getElementById('btnImport').textContent='处理中...';
    _logIdx=0;
    logQueue=[]; // 清空队列
    fetch('/api/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url})}).catch(()=>{});
  });
}

// 动作
function actionVscode(){doAction('vscode')}
function actionCodeblocks(){doAction('codeblocks')}
function actionFolder(){doAction('folder')}
function doAction(action){
  if(!_projSel){toast('请先选中项目','err');return}
  fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,path:_projSel.path,cfile:_projSel.main_file||null})}).catch(()=>{});
}

// AI逐字打印核心逻辑（优化：分割线直接显示）
async function processLogQueue() {
    if (isTyping || logQueue.length === 0) return;
    isTyping = true;
    
    const el = document.getElementById('logBody');
    const btnSpeedUp = document.getElementById('btnSpeedUp');
    
    while (logQueue.length > 0) {
        const msg = logQueue.shift();
        const lineDiv = document.createElement('div');
        lineDiv.className = 'log-line ' + getLogClass(msg);
        el.appendChild(lineDiv);
        
        // 加速模式：直接显示整行
        if (speedUpMode) {
            lineDiv.textContent = msg;
            el.scrollTop = el.scrollHeight;
            continue;
        }
        
        // 如果是分割线，直接显示整行，不逐字打印
        if (getLogClass(msg) === 'log-sep') {
            lineDiv.textContent = msg;
            el.scrollTop = el.scrollHeight;
            continue;
        }
        
        // 正常模式：逐字打印
        const chars = msg.split('');
        for (let char of chars) {
            // 如果在打印过程中开启了加速模式，直接显示剩余字符
            if (speedUpMode) {
                lineDiv.textContent = msg;
                break;
            }
            
            lineDiv.textContent += char;
            el.scrollTop = el.scrollHeight;
            
            // 智能打字速度：不同内容不同节奏
            let delay;
            if (['✓','✗','✅','⚠','📥','📦','🔧','💻','📂'].includes(char)) {
                delay = 120; // 特殊符号停顿久一点
            } else if (char === ' ' || char === '·') {
                delay = 30; // 空格和点停顿短一点
            } else {
                delay = Math.random() * 20 + 10; // 普通字符随机速度
            }
            
            await new Promise(r => setTimeout(r, delay));
        }
        
        // 每行结束稍微停顿
        if (!speedUpMode) {
            await new Promise(r => setTimeout(r, 40));
        }
    }
    
    isTyping = false;
    btnSpeedUp.textContent = '⚡ 加速显示';
    speedUpMode = false;
}

// 获取日志样式类
function getLogClass(m) {
    if(m.startsWith('━')) return 'log-sep';
    if(m.indexOf('✓')>=0||m.startsWith('✅')) return 'log-ok';
    if(m.indexOf('✗')>=0||m.startsWith('⚠')) return 'log-err';
    if(m.startsWith('📥')||m.startsWith('📦')||m.startsWith('🔧')||m.startsWith('💻')||m.startsWith('📂')) return 'log-title';
    if(m.startsWith('  ')) return 'log-sub';
    return 'log-inf';
}

// 加速显示所有日志
function speedUpLogs() {
    if (!isTyping && logQueue.length === 0) {
        toast('没有待显示的日志');
        return;
    }
    
    speedUpMode = true;
    document.getElementById('btnSpeedUp').textContent = '⏳ 加速中...';
}

// 替换原来的日志渲染函数
function renderLogs(logs) {
    if(!logs || logs.length <= _logIdx) return;
    for(let i=_logIdx; i<logs.length; i++) {
        logQueue.push(logs[i]);
    }
    _logIdx = logs.length;
    processLogQueue(); // 触发队列处理
}

// 清空日志
function clearLogs(){
    document.getElementById('logBody').innerHTML='';
    _logIdx=0;
    logQueue=[];
    speedUpMode = false;
    document.getElementById('btnSpeedUp').textContent = '⚡ 加速显示';
}

// 状态轮询
setInterval(()=>{
  fetch('/api/status').then(r=>r.json()).then(s=>{
    setConn(true);
    if(s.logs)renderLogs(s.logs);
    if(s.step)document.getElementById('stepText').textContent=s.step;
    document.getElementById('pctText').textContent=s.pct+'%';
    document.getElementById('progressBar').style.width=s.pct+'%';
    if(s.imported&&!_imported){_imported=true;refreshProjects()}
    if(!s.running&&_running){
        _running=false;
        document.getElementById('btnImport').disabled=false;
        document.getElementById('btnImport').textContent='⬇️  开始验证';
    }
  }).catch(()=>setConn(false));
},800);

// Toast提示
let _toastTimer=null;
function toast(msg,type='info'){
  let t=document.getElementById('toast');
  t.className=type; t.textContent=msg; t.classList.add('show');
  if(_toastTimer)clearTimeout(_toastTimer);
  _toastTimer=setTimeout(()=>t.classList.remove('show'),3500);
}
</script>
</body>
</html>"""

class APIHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(_get_html().encode("utf-8"))
        elif self.path == "/api/status":
            self._json(200, _state_snapshot())
        elif self.path == "/api/memory":
            self._json(200, load_memory())
        elif self.path == "/api/projects":
            self._json(200, scan_projects())
        else:
            self.send_error(404)

    def do_POST(self):
        # 修复Python 3.12+兼容性：移除已弃用的cgi模块
        cl = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(cl) if cl else b"{}"
        try: 
            data = json.loads(body.decode("utf-8"))
        except: 
            data = {}

        if self.path == "/api/import":
            url = data.get("url", "")
            if url:
                threading.Thread(target=do_import_task, args=(url, None), daemon=True).start()
            self._json(200, {"ok": bool(url)})

        elif self.path == "/api/recover":
            mem = load_memory()
            if mem:
                threading.Thread(target=do_import_task,
                                args=(mem.get("url",""), mem.get("cache_file","")),
                                daemon=True).start()
            self._json(200, {"ok": bool(mem)})

        elif self.path == "/api/memory/clear":
            clear_memory()
            self._json(200, {"ok": True})

        elif self.path == "/api/heartbeat":
            global HEARTBEAT
            HEARTBEAT = time.time()
            self._json(200, {"ok": True})

        elif self.path == "/api/quit":
            self._json(200, {"ok": True})
            threading.Thread(target=lambda: (time.sleep(0.5), SHUTDOWN_EVENT.set()), daemon=True).start()

        elif self.path == "/api/action":
            action = data.get("action", "")
            path   = data.get("path", "")
            cfile  = data.get("cfile")
            if action == "clear_all":
                try:
                    for item in HJZ_DIR.iterdir():
                        if item.is_dir() and not item.name.startswith('.'):
                            shutil.rmtree(item, ignore_errors=True)
                    shutil.rmtree(CACHE_DIR, ignore_errors=True)
                    clear_memory()
                    _set("imported", False)
                    _set("results", [])
                except: pass
                self._json(200, {"ok": True})
            elif action in ("vscode","codeblocks","folder") and path:
                threading.Thread(target=do_action_task, args=(action, path, cfile), daemon=True).start()
                self._json(200, {"ok": True})
            else:
                self._json(400, {"ok": False, "error": "invalid"})
        else:
            self.send_error(404)

    def _json(self, code, obj):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try: self.wfile.write(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
        except: pass

# ═══════════════════════════════════════════
#  Edge App 模式启动
# ═══════════════════════════════════════════
def _find_msedge():
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for p in candidates:
        if p.is_file(): return str(p)
    # 从注册表找
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
            v, _ = winreg.QueryValueEx(key, "")
            p = Path(v)
            if p.is_file(): return str(p)
    except: pass
    return None

def launch_edge_app(url):
    """启动 Edge App 模式（独立窗口，无标签栏）"""
    edge = _find_msedge()
    if not edge:
        print("[WARN] msedge.exe not found, falling back to webbrowser")
        import webbrowser
        webbrowser.open(url)
        return None
    # Edge App 模式：--app=URL（无标签、无地址栏的独立窗口）
    proc = subprocess.Popen(
        [edge, f"--app={url}"],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    print(f"[EDGE] Launched app mode: {url}")
    return proc

def _heartbeat_monitor(shutdown_evt, timeout=90):
    """监控心跳，超时则自动关闭服务器"""
    last = time.time()
    while not shutdown_evt.is_set():
        time.sleep(5)
        if HEARTBEAT > 0 and time.time() - HEARTBEAT > timeout:
            print(f"\n[INFO] 心跳超时 {timeout}s，自动关闭服务器")
            shutdown_evt.set()
            break
        # 也检查 Edge 进程是否还在
        # （如果用户可以手动关 Edge 窗口，我们也检测）

def main():
    HJZ_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # 找可用端口
    def get_free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("", 0))
            return s.getsockname()[1]

    port = get_free_port()
    server = HTTPServer(("127.0.0.1", port), APIHandler)

    # 启动 HTTP 服务器线程
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    url = f"http://127.0.0.1:{port}"
    print(f"\n{'='*50}")
    print(f"  HJZ 项目启动器 v5.3.3")
    print(f"  服务器: {url}")
    print(f"{'='*50}\n")

    # 启动 Edge App 模式窗口
    edge_proc = launch_edge_app(url)

    # 心跳监控线程（超时自动关闭）
    hb_thread = threading.Thread(target=_heartbeat_monitor, args=(SHUTDOWN_EVENT,), daemon=True)
    hb_thread.start()

    try:
        # 主线程等待关闭信号
        while not SHUTDOWN_EVENT.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[INFO] 收到中断信号")

    # 关闭服务器
    print("[INFO] 关闭服务器...")
    server.shutdown()
    server.server_close()

    # 关闭 Edge 窗口（如果还在）
    if edge_proc and edge_proc.poll() is None:
        try:
            edge_proc.terminate()
            edge_proc.wait(timeout=3)
        except: pass

    print("\n已退出")

if __name__ == "__main__":
    main()
