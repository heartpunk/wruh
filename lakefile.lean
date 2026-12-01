import Lake
open Lake DSL

package wruh

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "2ffb54035f50b7f539a686a8dcb1dbc9446070d0"

lean_lib Wruh where
  globs := #[`Wruh.*]

lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
