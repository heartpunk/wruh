import Lake
open Lake DSL

package wruh where
  -- Callers choose how to interpret underspecified floating-point results.
  leanOptions := #[⟨`weak.linter.concreteInstances, false⟩]

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "e2c4f6f2fe76fde042dd514e5b8960cb027ed9ff"

@[default_target]
lean_lib Wruh where
  globs := #[`Wruh.*]

@[default_target]
lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
