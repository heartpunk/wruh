import Lake
open Lake DSL

package wruh where
  -- Callers choose how to interpret underspecified floating-point results.
  leanOptions := #[⟨`weak.linter.concreteInstances, false⟩]

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "f255cf18e8127a5ab96ff20523b7d15d08ffa55c"

@[default_target]
lean_lib Wruh where
  globs := #[`Wruh.*]

@[default_target]
lean_exe «wruh-fresh» where
  root := `Wruh.EquanimityMain
