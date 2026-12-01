import Lake
open Lake DSL

package wruh where
  -- Callers choose how to interpret underspecified floating-point results.
  leanOptions := #[⟨`weak.linter.concreteInstances, false⟩]

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "c44c5df9e78220457086c16afe042c9f0f89ed17"

@[default_target]
lean_lib Wruh where
  globs := #[`Wruh.*]

@[default_target]
lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
