import subprocess, tempfile, unittest, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from jarvis_ci_strict_review import StrictReviewError,collect_review,review_range
class StrictReviewGateTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
  subprocess.run(["git","init","-q","-b","main",str(self.root)],check=True)
  subprocess.run(["git","config","user.email","jarvis@example.invalid"],cwd=self.root,check=True)
  subprocess.run(["git","config","user.name","JARVIS CI"],cwd=self.root,check=True)
  (self.root/"worker.ts").write_text("export const answer = 1;\n",encoding="utf-8")
  self.commit("baseline"); self.base=self.sha("HEAD")
  subprocess.run(["git","branch","feature"],cwd=self.root,check=True)
 def tearDown(self): self.temp.cleanup()
 def commit(self,message):
  subprocess.run(["git","add","-A"],cwd=self.root,check=True); subprocess.run(["git","commit","-qm",message],cwd=self.root,check=True)
 def sha(self,ref): return subprocess.check_output(["git","rev-parse",ref],cwd=self.root,text=True).strip()
 def event(self): return {"pull_request":{"base":{"sha":self.base},"head":{"sha":self.sha("HEAD")}}}
 def test_safe_diff(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); (self.root/"worker.ts").write_text("export const answer = 42;\n")
  self.commit("safe"); self.assertEqual([],collect_review(self.root,"pull_request",self.event()))
 def test_dynamic_execution_blocked(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); bad="ev"+"al"; (self.root/"worker.ts").write_text(f"export const answer = {bad}('42');\n")
  self.commit("unsafe"); self.assertIn("dynamic_code_execution",{x["rule"] for x in collect_review(self.root,"pull_request",self.event())})
 def test_whitespace_blocked(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); (self.root/"worker.ts").write_text("export const answer = 42;  \n")
  self.commit("whitespace"); self.assertIn("diff_whitespace_error",{x["rule"] for x in collect_review(self.root,"pull_request",self.event())})
 def test_malformed_pr_refs_fail_closed(self):
  with self.assertRaises(StrictReviewError): review_range("pull_request",{"pull_request":{"base":{},"head":{}}},self.root)
 def test_first_push_uses_origin_main(self):
  subprocess.run(["git","update-ref","refs/remotes/origin/main",self.base],cwd=self.root,check=True); subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True)
  (self.root/"worker.ts").write_text("export const answer = 7;\n"); self.commit("first push"); after=self.sha("HEAD")
  self.assertEqual((self.base,after,False),review_range("push",{"before":"0"*40,"after":after},self.root))
 def test_dispatch_uses_head_parent(self):
  (self.root/"worker.ts").write_text("export const answer = 9;\n"); self.commit("dispatch"); head=self.sha("HEAD")
  self.assertEqual((self.base,head,False),review_range("workflow_dispatch",{},self.root))
 def test_unsupported_event_fails_closed(self):
  with self.assertRaises(StrictReviewError): review_range("schedule",{},self.root)
 def test_empty_diff_fails_closed(self):
  with self.assertRaises(StrictReviewError): collect_review(self.root,"pull_request",self.event())
 def test_symlink_blocked(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); (self.root/"target.txt").write_text("outside"); (self.root/"link.txt").symlink_to("target.txt")
  self.commit("symlink"); self.assertIn("non_regular_git_entry",{x["rule"] for x in collect_review(self.root,"pull_request",self.event())})
 def test_binary_blocked(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); (self.root/"image.bin").write_bytes(bytes([0,159,146,150,255]))
  self.commit("binary"); self.assertIn("binary_diff_unreviewable",{x["rule"] for x in collect_review(self.root,"pull_request",self.event())})
 def test_regular_new_file_allowed(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); (self.root/"new.txt").write_text("ordinary text\\n")
  self.commit("new regular file")
  self.assertEqual([],collect_review(self.root,"pull_request",self.event()))
 def test_lfs_pointer_blocked(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True)
  prefix="version https://git-lfs."+"github.com/spec/v1"
  (self.root/"asset.txt").write_text(prefix+"\\noid sha256:"+"a"*64+"\\nsize 1\\n")
  self.commit("LFS pointer")
  self.assertIn("lfs_pointer_unreviewable",{x["rule"] for x in collect_review(self.root,"pull_request",self.event())})
 def test_over_300_files_blocked(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True)
  for i in range(301): (self.root/f"file-{i}.txt").write_text(f"{i}\n")
  self.commit("oversized")
  with self.assertRaisesRegex(StrictReviewError,"300-file"): collect_review(self.root,"pull_request",self.event())
 def test_push_range(self):
  subprocess.run(["git","checkout","-q","feature"],cwd=self.root,check=True); (self.root/"worker.ts").write_text("export const answer = 2;\n")
  self.commit("first"); a=self.sha("HEAD"); (self.root/"worker.ts").write_text("export const answer = 3;\n"); self.commit("second"); b=self.sha("HEAD")
  self.assertEqual((a,b,False),review_range("push",{"before":a,"after":b},self.root))
if __name__=="__main__": unittest.main()
