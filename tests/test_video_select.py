import sys,unittest,tempfile,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from video.select_topics import select_topics,score_story,load_history,save_history,HistoryError
from video.make_script import make_script
def story(id_,cat,title,extra=""):
    body=(title+"台灣油價物價AI半導體晶片內容說明"*12)
    return {"id":id_,"category":{"zh":cat},"title":{"zh":title},"summary":{"zh":title+"摘要"},
            "content":{"zh":body},"source":{"zh":"測試來源"},"url":"https://example.com/x","publishedAt":"2026-12-22T07:00:00+08:00"}
class T(unittest.TestCase):
    def setUp(self): self.s=[story("1","安全與外交","全球戰爭停火事件"),story("2","金融與貿易","台股油價物價新聞"),story("3","科技與供應鏈","AI半導體晶片突破")]
    def test_three(self):
        r=select_topics(self.s); self.assertEqual(r["taiwan_finance"]["story"]["id"],"2"); self.assertEqual(r["ai_tech"]["story"]["id"],"3")
    def test_global_not_steal(self):
        r=select_topics(self.s); self.assertEqual(r["global"]["story"]["id"],"1")
    def test_low_score(self):
        low={"id":"9","category":{"zh":"文化與生活"},"title":{"zh":"小事"},"summary":{"zh":"x"},"content":{"zh":"短"}}
        self.assertLess(score_story(low,"global"),5); self.assertIsNone(select_topics([low])["global"])
    def test_id_dedup(self):
        r=select_topics(self.s,{"produced_ids":["2"],"produced_hashes":[],"produced_keywords":[]})
        self.assertNotEqual((r["taiwan_finance"] or {}).get("story",{}).get("id"),"2")
    def test_hash_dedup(self):
        from video.select_topics import _title_hash
        r=select_topics(self.s,{"produced_ids":[],"produced_hashes":[_title_hash(self.s[1])],"produced_keywords":[]})
        self.assertNotEqual((r["taiwan_finance"] or {}).get("story",{}).get("id"),"2")
    def test_keyword_dedup(self):
        r=select_topics(self.s,{"produced_ids":[],"produced_hashes":[],"produced_keywords":["台股","油價"]})
        self.assertNotEqual((r["taiwan_finance"] or {}).get("story",{}).get("id"),"2")
    def test_missing_id_title(self):
        bad=dict(self.s[0]); bad["id"]=""; self.assertIsNone(select_topics([bad])["global"])
        bad2=story("5","安全與外交","  "); self.assertIsNone(select_topics([bad2])["global"])
    def test_history_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; p.write_text("{bad")
            with self.assertRaises(HistoryError): load_history(p)
            self.assertTrue(Path(str(p)+".corrupt.bak").exists())
    def test_history_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; save_history(p,{"produced_ids":["1"]}); self.assertEqual(load_history(p)["produced_ids"],["1"])
    def test_history_lock(self):
        # 殘留 lock 檔(無程序持鎖)不阻止取得 OS 鎖
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; Path(str(p)+".lock").write_text("x")
            save_history(p,{"produced_ids":["1"]},timeout=0.2)
            self.assertEqual(load_history(p)["produced_ids"],["1"])
            self.assertTrue(Path(str(p)+".lock").exists())
    def test_script_length(self):
        s=make_script(self.s[1]); self.assertTrue(205<=s["char_count"]<=250)
    def test_script_reject_short(self):
        with self.assertRaises(ValueError): make_script({"id":"x","title":{"zh":"t"}})
    def test_script_bad_url(self):
        bad=dict(self.s[1]); bad["url"]="notaurl"
        with self.assertRaises(ValueError): make_script(bad)
    def test_impact_unsupported_omitted(self):
        s=make_script(self.s[1],taiwan_impact="編造的影響不在原文"); self.assertNotIn("編造",s["text"])
    def test_rerun_no_repeat(self):
        r=select_topics(self.s,{"produced_ids":["1","2","3"],"produced_hashes":[],"produced_keywords":[]})
        self.assertTrue(all(v is None for v in r.values()))
    def test_source_preserved(self):
        s=make_script(self.s[1]); self.assertEqual(s["news_id"],"2"); self.assertTrue(s["source_url"])

from video.select_topics import select_and_record_topics,cancel_reservation,fail_reservation,complete_reservation
import threading
class Tx(unittest.TestCase):
    def setUp(self): self.s=[story("1","安全與外交","全球戰爭停火事件"),story("2","金融與貿易","台股油價物價新聞"),story("3","科技與供應鏈","AI半導體晶片突破")]
    def test_tx_normal_and_rerun(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; r=select_and_record_topics(self.s,p)
            self.assertEqual(len(r["reserved"]),3); self.assertTrue(all(x["status"]=="reserved" for x in r["reserved"]))
            r2=select_and_record_topics(self.s,p); self.assertEqual(r2["reserved"],[])
    def test_tx_concurrent_no_dup(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; outs=[]
            ts=[threading.Thread(target=lambda:outs.append(select_and_record_topics(self.s,p,timeout=5))) for _ in range(2)]
            [t.start() for t in ts]; [t.join() for t in ts]
            ids=[x["news_id"] for o in outs for x in o["reserved"]]; self.assertEqual(len(ids),len(set(ids)))
    def test_tx_lock_timeout_residual(self):
        # 殘留 lock 檔不阻止交易;lock 檔永久保留
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; Path(str(p)+".lock").write_text("x")
            r=select_and_record_topics(self.s,p,timeout=0.2)
            self.assertEqual(len(r["reserved"]),3)
            self.assertTrue(Path(str(p)+".lock").exists())
    def test_tx_corrupt_backup_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; p.write_text("{bad"); Path(str(p)+".corrupt.bak").write_text("old")
            with self.assertRaises(HistoryError): select_and_record_topics(self.s,p)
            self.assertEqual(Path(str(p)+".corrupt.bak").read_text(),"old")
            self.assertGreater(len(list(Path(d).glob("*.bak"))),1)
    def test_tx_old_format(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; p.write_text(json.dumps({"produced_ids":["2"]}))
            r=select_and_record_topics(self.s,p); self.assertNotIn("2",[x["news_id"] for x in r["reserved"]])
    def test_tx_version_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"
            with self.assertRaises(HistoryError): select_and_record_topics(self.s,p,expected_version=99)
    def test_tx_cancel_and_fail_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; r=select_and_record_topics(self.s,p); cancel_reservation(p,r["task_id"])
            r2=select_and_record_topics(self.s,p); self.assertEqual(len(r2["reserved"]),3)
            fail_reservation(p,r2["task_id"]); r3=select_and_record_topics(self.s,p); self.assertEqual(len(r3["reserved"]),3)
            complete_reservation(p,r3["task_id"]); self.assertEqual(select_and_record_topics(self.s,p)["reserved"],[])
    def test_tx_no_tmp_residue(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; select_and_record_topics(self.s,p)
            self.assertEqual(list(Path(d).glob("*.tmp")),[]); self.assertTrue(Path(str(p)+".lock").exists())

from video.select_topics import _history_lock
import os, multiprocessing as mp
def _mp_hold(path,ready,release):
    with _history_lock(path,timeout=5):
        ready.set(); release.wait(10)
def _mp_select(stories,path,q):
    try:
        r=select_and_record_topics(stories,path,timeout=10)
        q.put([x["news_id"] for x in r["reserved"]])
    except Exception as e:
        q.put(["ERROR",str(e)])
class LockT(unittest.TestCase):
    def test_lock_normal_release_file_remains(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; lock=Path(str(p)+".lock")
            with _history_lock(p):
                # 不寫入 PID/時間/UUID 診斷資訊,lock 檔內容不被依賴
                self.assertEqual(lock.read_bytes(),b"")
            self.assertTrue(lock.exists())  # 固定 lock 檔不刪除
            self.assertEqual(lock.read_bytes(),b"")
            with _history_lock(p,timeout=0.2): pass  # 釋放後可再取得
    def test_lock_reentry_timeout(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"
            with _history_lock(p):
                with self.assertRaises(HistoryError):
                    with _history_lock(p,timeout=0.2): pass
            with _history_lock(p,timeout=0.2): pass
    def test_lock_relative_and_absolute_same_lock(self):
        from video.select_topics import _lock_path
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; cwd=os.getcwd()
            try:
                os.chdir(d)
                self.assertEqual(_lock_path("h.json"),_lock_path(p))
                self.assertEqual(_lock_path("./sub/../h.json"),_lock_path(p))
                with _history_lock("h.json"):
                    with self.assertRaises(HistoryError):
                        with _history_lock(p,timeout=0.2): pass
                with _history_lock(p):
                    with self.assertRaises(HistoryError):
                        with _history_lock("h.json",timeout=0.2): pass
            finally:
                os.chdir(cwd)
    def test_lock_symlink_dir_and_file_same_lock(self):
        from video.select_topics import _lock_path
        with tempfile.TemporaryDirectory() as d:
            real=Path(d)/"real"; real.mkdir(); p=real/"h.json"; p.write_text("{}")
            linkdir=Path(d)/"linkdir"; linkfile=Path(d)/"link.json"
            try:
                linkdir.symlink_to(real,target_is_directory=True)
                linkfile.symlink_to(p)
            except (OSError,NotImplementedError) as e:
                self.skipTest(f"symlink unavailable: {e}")
            self.assertEqual(_lock_path(linkdir/"h.json"),_lock_path(p))
            self.assertEqual(_lock_path(linkfile),_lock_path(p))
            with _history_lock(linkdir/"h.json"):
                with self.assertRaises(HistoryError):
                    with _history_lock(p,timeout=0.2): pass
                with self.assertRaises(HistoryError):
                    with _history_lock(linkfile,timeout=0.2): pass
            with _history_lock(p,timeout=0.2): pass
    def test_lock_no_diagnostic_write_preserves_content(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; lock=Path(str(p)+".lock"); lock.write_text("preexisting")
            with _history_lock(p):
                self.assertEqual(lock.read_text(),"preexisting")
            self.assertTrue(lock.exists()); self.assertEqual(lock.read_text(),"preexisting")
            with _history_lock(p,timeout=0.2): pass
    def test_lock_exception_releases(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"
            with self.assertRaises(ValueError):
                with _history_lock(p): raise ValueError("boom")
            with _history_lock(p,timeout=0.2): pass
            self.assertTrue(Path(str(p)+".lock").exists())
    def test_lock_threads_mutual_exclusion(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; peak=[0]; cur=[0]; guard=threading.Lock()
            def worker():
                with _history_lock(p,timeout=5):
                    with guard:
                        cur[0]+=1; peak[0]=max(peak[0],cur[0])
                    time.sleep(0.05)
                    with guard: cur[0]-=1
            ts=[threading.Thread(target=worker) for _ in range(4)]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(peak[0],1); self.assertTrue(Path(str(p)+".lock").exists())
    def test_lock_multiprocess_mutex_and_timeout(self):
        ctx=mp.get_context("fork") if "fork" in mp.get_all_start_methods() else mp.get_context()
        with tempfile.TemporaryDirectory() as d:
            p=str(Path(d)/"h.json"); ready=ctx.Event(); release=ctx.Event()
            proc=ctx.Process(target=_mp_hold,args=(p,ready,release)); proc.start()
            try:
                self.assertTrue(ready.wait(5))
                with self.assertRaises(HistoryError):
                    with _history_lock(p,timeout=0.3): pass
            finally:
                release.set(); proc.join(5)
            self.assertEqual(proc.exitcode,0)
            with _history_lock(p,timeout=2): pass  # 正常結束後可取得
    def test_lock_multiprocess_killed_holder_releases(self):
        ctx=mp.get_context("fork") if "fork" in mp.get_all_start_methods() else mp.get_context()
        with tempfile.TemporaryDirectory() as d:
            p=str(Path(d)/"h.json"); ready=ctx.Event(); release=ctx.Event()
            proc=ctx.Process(target=_mp_hold,args=(p,ready,release)); proc.start()
            self.assertTrue(ready.wait(5)); proc.terminate(); proc.join(5)
            with _history_lock(p,timeout=2): pass  # 強制終止後 OS 自動釋放
    def test_lock_multiprocess_select_no_dup(self):
        ctx=mp.get_context("fork") if "fork" in mp.get_all_start_methods() else mp.get_context()
        s=[story("1","安全與外交","全球戰爭停火事件"),story("2","金融與貿易","台股油價物價新聞"),story("3","科技與供應鏈","AI半導體晶片突破")]
        with tempfile.TemporaryDirectory() as d:
            p=str(Path(d)/"h.json"); q=ctx.Queue()
            procs=[ctx.Process(target=_mp_select,args=(s,p,q)) for _ in range(2)]
            [x.start() for x in procs]; outs=[q.get(timeout=10) for _ in procs]; [x.join(5) for x in procs]
            ids=[i for o in outs for i in o]
            self.assertNotIn("ERROR",ids); self.assertEqual(len(ids),len(set(ids))); self.assertEqual(len(ids),3)

import errno
from unittest import mock
import video.select_topics as st
class LockErrorT(unittest.TestCase):
    def _fd(self,d):
        return os.open(Path(d)/"x.lock",os.O_CREAT|os.O_RDWR,0o644)
    def _fake_fcntl(self,side):
        f=mock.Mock(); f.LOCK_EX=2; f.LOCK_NB=1; f.LOCK_UN=8; f.flock=mock.Mock(side_effect=side); return f
    def test_linux_contention_returns_false(self):
        with tempfile.TemporaryDirectory() as d:
            fd=self._fd(d)
            try:
                for err in (errno.EACCES,errno.EAGAIN,errno.EWOULDBLOCK):
                    fake=self._fake_fcntl(OSError(err,"locked"))
                    with mock.patch.object(st,"fcntl",fake):
                        self.assertFalse(st._try_os_lock(fd))
            finally: os.close(fd)
    def test_linux_eintr_retries_not_contention(self):
        with tempfile.TemporaryDirectory() as d:
            fd=self._fd(d)
            try:
                fake=self._fake_fcntl([InterruptedError(errno.EINTR,"intr"),None])
                with mock.patch.object(st,"fcntl",fake):
                    self.assertTrue(st._try_os_lock(fd)); self.assertEqual(fake.flock.call_count,2)
            finally: os.close(fd)
    def test_linux_noncontention_raises_no_retry(self):
        with tempfile.TemporaryDirectory() as d:
            fd=self._fd(d)
            try:
                for err in (errno.EINVAL,errno.EBADF,errno.ENOLCK,errno.EPERM):
                    fake=self._fake_fcntl(OSError(err,"bad"))
                    with mock.patch.object(st,"fcntl",fake):
                        with self.assertRaises(HistoryError): st._try_os_lock(fd)
                        self.assertEqual(fake.flock.call_count,1)
            finally: os.close(fd)
    def test_windows_contention_and_noncontention(self):
        with tempfile.TemporaryDirectory() as d:
            fd=self._fd(d)
            try:
                def fake_msvcrt(side):
                    m=mock.Mock(); m.LK_NBLCK=2; m.LK_UNLCK=0; m.locking=mock.Mock(side_effect=side); return m
                e=OSError(errno.EACCES,"locked")
                with mock.patch.object(st,"fcntl",None),mock.patch.object(st,"msvcrt",fake_msvcrt(e)):
                    self.assertFalse(st._try_os_lock(fd))
                e2=OSError(errno.EACCES,"locked"); e2.winerror=33
                with mock.patch.object(st,"fcntl",None),mock.patch.object(st,"msvcrt",fake_msvcrt(e2)):
                    self.assertFalse(st._try_os_lock(fd))
                with mock.patch.object(st,"fcntl",None),mock.patch.object(st,"msvcrt",fake_msvcrt(OSError(errno.EINVAL,"bad"))):
                    with self.assertRaises(HistoryError): st._try_os_lock(fd)
                m=fake_msvcrt([InterruptedError(errno.EINTR,"intr"),None])
                with mock.patch.object(st,"fcntl",None),mock.patch.object(st,"msvcrt",m):
                    self.assertTrue(st._try_os_lock(fd)); self.assertEqual(m.locking.call_count,2)
            finally: os.close(fd)
    def test_unlock_eintr_retry_and_error_propagates(self):
        with tempfile.TemporaryDirectory() as d:
            fd=self._fd(d)
            try:
                fake=self._fake_fcntl([InterruptedError(errno.EINTR,"intr"),None])
                with mock.patch.object(st,"fcntl",fake):
                    st._os_unlock(fd); self.assertEqual(fake.flock.call_count,2)
                fake=self._fake_fcntl(OSError(errno.EINVAL,"bad"))
                with mock.patch.object(st,"fcntl",fake):
                    with self.assertRaises(OSError): st._os_unlock(fd)
            finally: os.close(fd)
    def test_normal_body_unlock_failure_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"
            with mock.patch.object(st,"_os_unlock",side_effect=OSError(errno.EIO,"unlock fail")):
                with self.assertRaises(OSError):
                    with _history_lock(p): pass
            with _history_lock(p,timeout=0.2): pass  # close 已釋放
    def test_body_error_not_masked_by_unlock_failure(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"
            with mock.patch.object(st,"_os_unlock",side_effect=OSError(errno.EIO,"unlock fail")):
                with self.assertRaises(ValueError):
                    with _history_lock(p): raise ValueError("body")
            with _history_lock(p,timeout=0.2): pass
    def test_normal_body_close_failure_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; real_close=os.close
            def bad_close(fd):
                real_close(fd); raise OSError(errno.EIO,"close fail")
            with mock.patch.object(os,"close",bad_close):
                with self.assertRaises(OSError):
                    with _history_lock(p): pass
    def test_body_error_not_masked_by_close_failure(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; real_close=os.close
            def bad_close(fd):
                real_close(fd); raise OSError(errno.EIO,"close fail")
            with mock.patch.object(os,"close",bad_close):
                with self.assertRaises(ValueError):
                    with _history_lock(p): raise ValueError("body")
    def test_unlock_and_close_both_fail_raises_unlock(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; real_close=os.close
            def bad_close(fd):
                real_close(fd); raise OSError(errno.EIO,"close fail")
            with mock.patch.object(st,"_os_unlock",side_effect=OSError(errno.EINVAL,"unlock fail")),mock.patch.object(os,"close",bad_close):
                with self.assertRaises(OSError) as cm:
                    with _history_lock(p): pass
            self.assertEqual(cm.exception.errno,errno.EINVAL)
    def test_acquire_noncontention_close_failure_not_masked(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"h.json"; real_close=os.close
            def bad_close(fd):
                real_close(fd); raise OSError(errno.EIO,"close fail")
            fake=self._fake_fcntl(OSError(errno.EINVAL,"bad"))
            with mock.patch.object(st,"fcntl",fake),mock.patch.object(os,"close",bad_close):
                with self.assertRaises(HistoryError):
                    with _history_lock(p,timeout=5): pass
            self.assertEqual(fake.flock.call_count,1)  # 不進入 timeout 重試
    def test_lock_open_failure_immediate(self):
        with tempfile.TemporaryDirectory() as d:
            blocker=Path(d)/"file"; blocker.write_text("x")
            with self.assertRaises(HistoryError):
                with _history_lock(blocker/"h.json",timeout=5): pass

class WinCaseT(unittest.TestCase):
    @unittest.skipUnless(__import__("os").name=="nt","Windows only")
    def test_windows_case_path(self):
        from video.select_topics import _lock_path
        self.assertEqual(_lock_path(r"C:\Data\History.json"),_lock_path(r"c:\data\history.json"))

if __name__=="__main__": unittest.main()
