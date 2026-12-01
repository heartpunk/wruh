import Lake
open Lake DSL

package wruh

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "102684a1b5d3e5bc6a8a7dcd1a5211322a26c51f"

lean_lib Wruh where
  globs := #[`Wruh.*]

lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
