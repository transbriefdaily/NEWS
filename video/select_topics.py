"""三分類選題、0-10評分、三層去重、history安全（離線）。"""
import errno, hashlib, json, os, re, shutil, sys, tempfile, time, uuid
try:
 import fcntl
except ImportError:
 fcntl=None
try:
 import msvcrt
except ImportError:
 msvcrt=None
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
FINANCE_CATS={"金融與貿易","能源與物價"}; TECH_CATS={"科技與供應鏈"}
AI_KW=("AI","人工智慧","半導體","晶片","輝達","NVIDIA","台積電")
TW_KW=("台灣","台股","台幣","央行","經濟部","台電","油價","物價")
GLOBAL_KW=("戰爭","停火","地震","颱風","選舉","峰會","制裁","攻擊")
MIN_SCORE=5
def _zh(v):
    # 新聞欄位只接受 str 或 {"zh": str};其他型別視為缺失,不轉字串、不拋錯。
    if isinstance(v,str): return v
    if isinstance(v,dict):
        zh=v.get("zh","")
        return zh if isinstance(zh,str) else ""
    return ""
def story_text(s):
    if not isinstance(s,dict): return ""
    return _zh(s.get("title"))+_zh(s.get("summary"))+_zh(s.get("content"))
def score_story(s,cat):
    if cat not in ("global","taiwan_finance","ai_tech"): raise ValueError(f"未知分類:{cat!r}")
    if not isinstance(s,dict): return 0
    text=story_text(s); c=_zh(s.get("category")); score=0
    if len(_zh(s.get("content")))>=100: score+=2
    elif len(_zh(s.get("content")))>=50: score+=1
    if cat=="taiwan_finance":
        if c in FINANCE_CATS: score+=4
        if any(k in text for k in TW_KW): score+=3
    elif cat=="ai_tech":
        if c in TECH_CATS: score+=3
        if any(k in text for k in AI_KW): score+=4
    else:
        # global 必須有全球重大事件關聯:無 GLOBAL_KW 時即使內文長、
        # 有分類、提及台灣,也封頂在門檻之下,不得湊數入選。
        if not any(k in text for k in GLOBAL_KW): return min(score,MIN_SCORE-1)
        score+=4
        if c: score+=2
        if any(k in text for k in TW_KW): score+=1
    return min(score,10)
def _title_hash(s):
    if not isinstance(s,dict): return ""
    t=re.sub(r"[^\w\u4e00-\u9fff]","",_zh(s.get("title"))).lower()
    return hashlib.sha256(t.encode()).hexdigest()[:16] if t else ""
def _event_keywords(s):
    if not isinstance(s,dict): return set()
    t=_zh(s.get("title"))
    return {k for k in AI_KW+TW_KW+GLOBAL_KW if k in t}
class HistoryError(RuntimeError): pass
def _empty_history(): return {"produced_ids":[],"produced_hashes":[],"produced_keywords":[],"reserved":[],"version":0}
_RESERVED_STATUSES={"reserved","selected","completed","produced","cancelled","failed"}
def _str_list(v,name):
    if not isinstance(v,list) or not all(isinstance(x,str) for x in v):
        raise ValueError(f"{name} 必須是字串清單")
    return list(v)
def _validate_history(d):
    if not isinstance(d,dict): raise ValueError("history 必須是 dict")
    h=_empty_history()
    h["produced_ids"]=_str_list(d.get("produced_ids",[]),"produced_ids")
    # 舊欄位 produced_events 與 produced_hashes 同時存在時合併去重
    # (保序),舊資料不得被忽略。
    merged=[]
    for x in _str_list(d.get("produced_hashes",[]),"produced_hashes")+_str_list(d.get("produced_events",[]),"produced_events"):
        if x not in merged: merged.append(x)
    h["produced_hashes"]=merged
    h["produced_keywords"]=_str_list(d.get("produced_keywords",[]),"produced_keywords")
    reserved=d.get("reserved",[])
    if not isinstance(reserved,list): raise ValueError("reserved 必須是清單")
    h["reserved"]=[]
    for r in reserved:
        if not isinstance(r,dict) or not all(isinstance(r.get(k),str) and r.get(k) for k in ("task_id","news_id","category","created_at","status")):
            raise ValueError("reserved entry")
        if r["status"] not in _RESERVED_STATUSES: raise ValueError(f"reserved status 不合法:{r['status']!r}")
        entry=dict(r)
        if "title_hash" in entry and not isinstance(entry["title_hash"],str):
            raise ValueError("reserved title_hash 必須是字串")
        if "keywords" in entry:
            entry["keywords"]=_str_list(entry["keywords"],"reserved keywords")
        h["reserved"].append(entry)
    v=d.get("version",0)
    if not isinstance(v,int) or isinstance(v,bool) or v<0: raise ValueError("version")
    h["version"]=v
    return h
def load_history(path):
    p=Path(path)
    if not p.exists(): return _empty_history()
    try:
        return _validate_history(json.loads(p.read_text(encoding="utf-8")))
    except Exception as e:
        bak=Path(str(p)+".corrupt.bak")
        if bak.exists(): bak=Path(str(p)+f".corrupt.{int(time.time()*1000)}.{uuid.uuid4().hex[:8]}.bak")
        try:
            shutil.copy2(p,bak)
        except Exception as copy_error:
            # 備份失敗不得掩蓋原始損毀錯誤:兩者都寫入訊息,並以
            # 原始錯誤為 __cause__ 串接。
            raise HistoryError(f"history損毀停止選題:{e};備份至{bak.name}亦失敗:{copy_error}") from e
        raise HistoryError(f"history損毀已備份{bak.name}停止選題:{e}") from e
# Linux flock 競爭:EWOULDBLOCK(==EAGAIN) 為文件化行為;EACCES 為部分
# 平台/檔案系統回報的鎖衝突。Windows msvcrt.locking(LK_NBLCK) 鎖衝突
# 時 CRT 設定 errno=EACCES,底層 Win32 錯誤為 ERROR_LOCK_VIOLATION(33);
# EDEADLOCK 僅在 Windows 分支視為競爭。其他 errno 一律不是競爭。
_LINUX_CONTENTION={errno.EACCES,errno.EAGAIN,getattr(errno,"EWOULDBLOCK",errno.EAGAIN)}
_WINDOWS_CONTENTION={errno.EACCES,getattr(errno,"EDEADLOCK",36)}
def _is_contention(e,windows):
    if windows and getattr(e,"winerror",None)==33: return True
    return e.errno in (_WINDOWS_CONTENTION if windows else _LINUX_CONTENTION)
def _try_os_lock(fd):
    """非阻塞取得 OS 原生鎖;成功 True,已被持有(競爭) False。

    EINTR 立即重試該次系統呼叫(非競爭、不計入 timeout 競爭);
    非競爭 OSError(權限/路徑/檔案系統/不支援等)立即拋 HistoryError,
    不得進入 timeout 重試,更不得退回無鎖執行。
    """
    if fcntl is not None:
        while True:
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB); return True
            except InterruptedError:
                continue
            except OSError as e:
                if _is_contention(e,False): return False
                raise HistoryError(f"history鎖定失敗(errno={e.errno}):{e}") from e
    if msvcrt is not None:
        while True:
            try:
                os.lseek(fd,0,os.SEEK_SET)
                msvcrt.locking(fd,msvcrt.LK_NBLCK,1); return True
            except InterruptedError:
                continue
            except OSError as e:
                if _is_contention(e,True): return False
                raise HistoryError(f"history鎖定失敗(errno={e.errno}):{e}") from e
    raise HistoryError("此平台無可用 OS 檔案鎖(fcntl/msvcrt)")
def _os_unlock(fd):
    """釋放 OS 鎖;EINTR 重試,其他失敗向上拋出由呼叫端決定。"""
    while True:
        try:
            if fcntl is not None:
                fcntl.flock(fd,fcntl.LOCK_UN)
            elif msvcrt is not None:
                os.lseek(fd,0,os.SEEK_SET)
                msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
            return
        except InterruptedError:
            continue
def _lock_path(path):
    """標準化 History 路徑後導出固定 lock 路徑。

    resolve(strict=False) 將相對路徑轉為絕對路徑、消除 ./ ../,
    並解析已存在父目錄/檔案的符號連結,因此相對/絕對路徑、
    經符號連結目錄或符號連結檔案指向同一 History 時,都使用
    同一個 lock 檔。Windows 檔案系統不分大小寫,再以 normcase
    統一大小寫(僅影響 lock 路徑字串,不改變 History 路徑);
    POSIX 大小寫敏感,不做 normcase 以免不同檔案共用同一把鎖。
    外部程序若刪除/替換 lock 檔,新舊 inode 可能並存而使互斥
    失效——這是固定 lock 檔方案的已知限制,程式本身永不
    unlink/rename/替換 lock 檔。
    """
    p=Path(path).expanduser()
    try:
        p=p.resolve(strict=False)
    except (OSError,RuntimeError):
        p=Path(os.path.abspath(str(p)))
    if os.name=="nt":
        p=Path(os.path.normcase(str(p)))
    return Path(str(p)+".lock")
@contextmanager
def _history_lock(path,timeout=5):
    """固定 lock 檔 + OS 原生鎖(fcntl.flock / msvcrt.locking)。

    lock 檔永久保留、不 unlink/rename:所有程序鎖同一個 inode,
    避免刪檔後新舊 inode 並存導致互斥失效。程序正常結束/例外/
    被強制終止時 OS 自動釋放鎖,殘留 lock 檔不阻止下次取得。
    僅鎖競爭進入非阻塞重試至 timeout,逾時拋 HistoryError;
    非競爭錯誤立即停止。清理(unlock/close)失敗:交易正常時
    不得回報成功而向上拋出;交易已失敗時不掩蓋原始例外。
    """
    lock=_lock_path(path)
    try:
        lock.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(lock,os.O_CREAT|os.O_RDWR,0o644)
    except OSError as e:
        raise HistoryError(f"history lock檔無法開啟(errno={e.errno}):{e}") from e
    deadline=time.monotonic()+max(timeout,0)
    try:
        while not _try_os_lock(fd):
            if time.monotonic()>=deadline:
                raise HistoryError("history鎖逾時，安全停止")
            time.sleep(0.02)
    except BaseException:
        try: os.close(fd)
        except OSError: pass  # 清理失敗不掩蓋取得鎖的原始錯誤
        raise
    body_error=None
    try:
        # lock 檔只負責 OS 原生鎖定,不寫入 PID/時間/UUID 等診斷
        # 資訊,擁有權完全由 OS 鎖語義決定。
        yield
    except BaseException as e:
        body_error=e
    cleanup_errors=[]
    try: _os_unlock(fd)
    except BaseException as e: cleanup_errors.append(e)
    try: os.close(fd)
    except BaseException as e: cleanup_errors.append(e)
    if body_error is not None:
        if cleanup_errors: raise body_error from cleanup_errors[0]
        raise body_error
    if cleanup_errors:
        # 正常完成但 unlock/close 失敗:不得回報成功
        if len(cleanup_errors)>1: raise cleanup_errors[0] from cleanup_errors[1]
        raise cleanup_errors[0]
def _atomic_write(path,history):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=str(p.parent),suffix=".tmp")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(_validate_history(history),f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,p)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise
def save_history(path,history,timeout=5,expected_version=None):
    """在同一把鎖內讀磁碟版本、比對、寫入,防舊 History 覆蓋新資料。

    expected_version 未給時,以呼叫者 history 的 version(缺欄位視為 0)
    為預期版本;與磁碟現行版本不符即拋 HistoryError 且不寫入。
    檔案不存在時磁碟版本視為 0。成功回傳新版本號(舊呼叫端忽略
    回傳值不受影響)。
    """
    if expected_version is not None and (not isinstance(expected_version,int) or isinstance(expected_version,bool) or expected_version<0):
        raise ValueError("expected_version 必須是非負整數")
    with _history_lock(path,timeout):
        h=_validate_history(history)
        expected=h["version"] if expected_version is None else expected_version
        disk=load_history(path)
        if disk["version"]!=expected:
            raise HistoryError(f"history版本衝突:磁碟版本{disk['version']},預期版本{expected},停止寫入")
        h["version"]=disk["version"]+1; _atomic_write(path,h); return h["version"]
def select_topics(stories,history=None):
    if stories is None or isinstance(stories,(str,bytes,dict)):
        raise ValueError("stories 必須是新聞清單")
    stories=list(stories)
    # history=None 才用空 history;空 dict 是合法的空 history,不得被
    # `or` 替換;傳入的 history 一律先驗證(含舊欄位合併)。
    history=_empty_history() if history is None else _validate_history(history)
    pids=set(history["produced_ids"]); ph=set(history["produced_hashes"]); pkw=set(history["produced_keywords"])
    for r in history["reserved"]:
        if r["status"] in ("reserved","selected","completed","produced"):
            pids.add(r["news_id"])
            if r.get("title_hash"): ph.add(r["title_hash"])
            pkw|=set(r.get("keywords") or [])
    used_ids,used_h,used_kw,result=set(),set(),set(),{}
    seen_ids=set()
    def eligible(s,cat):
        if not isinstance(s,dict): return False
        sid=s.get("id")
        # ID 必須是非空白字串;int/list/bool/None 等一律不合格,不拋錯。
        if not isinstance(sid,str) or not sid.strip() or not _zh(s.get("title")).strip(): return False
        if sid in pids or sid in used_ids: return False
        h=_title_hash(s)
        if h in ph or h in used_h: return False
        kw=_event_keywords(s)
        # 保守:與已選/已製作關鍵詞重疊>=2視為同事件
        if len(kw & (pkw|used_kw))>=2: return False
        c=_zh(s.get("category")); text=story_text(s)
        if cat=="taiwan_finance" and c not in FINANCE_CATS and not any(k in text for k in TW_KW): return False
        if cat=="ai_tech" and not any(k in text for k in AI_KW): return False
        if cat=="global" and not any(k in text for k in GLOBAL_KW): return False
        return score_story(s,cat)>=MIN_SCORE
    for cat in ("taiwan_finance","ai_tech","global"):
        cands=[s for s in stories if eligible(s,cat)]
        if not cands: result[cat]=None; continue
        best=max(cands,key=lambda s:score_story(s,cat))
        result[cat]={"story":best,"score":score_story(best,cat)}
        used_ids.add(best["id"]); used_h.add(_title_hash(best)); used_kw|=_event_keywords(best)
    return result

def select_and_record_topics(stories,history_path,timeout=5,task_id=None,expected_version=None):
    """同一鎖內:讀取→驗證→選題→reserved→驗證→原子寫入。寫入失敗不回傳。"""
    task_id=task_id or uuid.uuid4().hex
    with _history_lock(history_path,timeout):
        history=load_history(history_path)
        if expected_version is not None and history["version"]!=expected_version:
            raise HistoryError("history版本衝突")
        result=select_topics(stories,history)
        now=datetime.now(timezone.utc).isoformat(); reserved=[]
        for cat,item in result.items():
            if not item: continue
            s=item["story"]
            entry={"task_id":task_id,"news_id":s["id"],"category":cat,"created_at":now,"status":"reserved","title_hash":_title_hash(s),"keywords":sorted(_event_keywords(s))}
            reserved.append(entry); history["reserved"].append(entry)
        history["version"]+=1; _validate_history(history)
        try: _atomic_write(history_path,history)
        except Exception as e: raise HistoryError(f"history寫入失敗，不回傳選題:{e}") from e
        return {"result":result,"task_id":task_id,"reserved":reserved,"version":history["version"]}
def _update_reservation(history_path,task_id,status,timeout=5):
    if status not in ("cancelled","failed","completed"): raise ValueError(status)
    with _history_lock(history_path,timeout):
        h=load_history(history_path); found=False
        for r in h["reserved"]:
            if r["task_id"]==task_id and r["status"]=="reserved":
                r["status"]=status; found=True
                if status=="completed":
                    if r["news_id"] not in h["produced_ids"]: h["produced_ids"].append(r["news_id"])
                    if r.get("title_hash") and r["title_hash"] not in h["produced_hashes"]: h["produced_hashes"].append(r["title_hash"])
                    for k in r.get("keywords") or []:
                        if k not in h["produced_keywords"]: h["produced_keywords"].append(k)
        if not found: raise HistoryError("找不到reserved task")
        h["version"]+=1; _atomic_write(history_path,h); return h
def cancel_reservation(history_path,task_id,timeout=5): return _update_reservation(history_path,task_id,"cancelled",timeout)
def fail_reservation(history_path,task_id,timeout=5): return _update_reservation(history_path,task_id,"failed",timeout)
def complete_reservation(history_path,task_id,timeout=5): return _update_reservation(history_path,task_id,"completed",timeout)
