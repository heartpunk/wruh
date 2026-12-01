import Lake
open Lake DSL

package wruh where
  -- Callers choose how to interpret underspecified floating-point results.
  leanOptions := #[⟨`weak.linter.concreteInstances, false⟩]

-- Keep the Lake edge on the same immutable AYXG revision as flake.lock.
require ayxg from git
  "https://github.com/heartpunk/ayxg.git" @ "80a59acd2baa84e3bc21f090f29f45c090468cd8"

@[default_target]
lean_lib Wruh where
  globs := #[`Wruh.*]

@[default_target]
lean_exe «wruh-fresh» where
  root := `Wruh.AngrMain
