import Lake
open Lake DSL

package wruh

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "e2c4f6f2fe76fde042dd514e5b8960cb027ed9ff"

lean_lib Wruh where
  globs := #[`Wruh.*]

lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
