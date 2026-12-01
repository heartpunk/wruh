import Lake
open Lake DSL

package wruh

-- Keep the Lake edge on the same immutable AYXG revision as flake.nix/flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "ccecc56afb2ab1a50325af8f1c20b80b5758d1dd"

lean_lib Wruh where
  globs := #[`Wruh.*]

lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
