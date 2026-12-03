import Wruh.AngrDriver
import Lean.Data.Json.Parser

/-! Lean owns the extraction loop; Python is a persistent Equanimity worker. -/
namespace Wruh.EquanimityMain

open Lean Ayxg.QfAbv Ayxg.QfAbv.JsonCodec Wruh.AngrDriver

private def checked {α : Type} : Except String α → IO α
  | .ok value => pure value
  | .error message => throw (IO.userError message)

private def readJson (output : IO.FS.Handle) : IO Json := do
  let line ← output.getLine
  if line.isEmpty then throw (IO.userError "Equanimity worker closed its output")
  checked (Json.parse line)

private def stringField (object : Json) (name : String) : IO String :=
  checked do
    let value ← field object name
    value.getStr?

private def arrayField (object : Json) (name : String) : IO (Array Json) :=
  checked do
    let value ← field object name
    value.getArr?

private def request (input output : IO.FS.Handle) (address : Nat) : IO Json := do
  input.putStrLn ((Json.mkObj [("op", toJson "step"), ("address", toJson address)]).compress)
  input.flush
  readJson output

private partial def splitArgs : List String → Option String → Array String →
    Except String (String × Array String)
  | [], some output, workerArgs => pure (output, workerArgs)
  | [], none, _ => throw "--output PATH is required"
  | "--output" :: output :: rest, _, workerArgs => splitArgs rest (some output) workerArgs
  | "--output" :: [], _, _ => throw "--output requires a path"
  | argument :: rest, output, workerArgs => splitArgs rest output (workerArgs.push argument)

private def runSites (Γ : Ctx) (input output : IO.FS.Handle)
    (declarations architecture : Json) (inventory : Json)
    (roots : Array (TypedExpr Γ)) : IO (Json × Array (TypedExpr Γ)) := do
  let siteRecords ← arrayField inventory "sites"
  let mut sites : List (Site Γ) := []
  let mut occurrences : List Json := []
  let mut unmodeled : Array (Nat × Json) := #[]
  for record in siteRecords do
    let address ← checked (natField record "address")
    let occurrence ← checked (field record "occurrence")
    let occurrenceId ← checked (natField occurrence "static_occurrence_id")
    let response ← request input output address
    if (← stringField response "kind") == "unmodeled" then
      let actualAddress ← checked (natField response "address")
      if actualAddress != address then
        throw (IO.userError "Equanimity response does not match requested site")
      let reason ← stringField response "reason"
      unmodeled := unmodeled.push (occurrenceId, Json.mkObj [
        ("static_occurrence_id", toJson occurrenceId), ("reason", toJson reason)])
    else
      sites := (← checked (parseSite Γ address occurrenceId response)) :: sites
    occurrences := occurrence :: occurrences
  let gaps := (unmodeled.qsort (fun a b => a.1 < b.1)).map Prod.snd
  pure <| (extractionJson declarations architecture occurrences.reverse sites.reverse gaps).run roots

private def run (args : List String) : IO Unit := do
  let (outputPath, workerArgs) ← checked (splitArgs args none #[])
  let some ayxgSource ← IO.getEnv "WRUH_AYXG_SOURCE"
    | throw (IO.userError "WRUH_AYXG_SOURCE must name the AYXG expression-parity source")
  let cwd ← IO.currentDir
  let priorPythonPath ← IO.getEnv "PYTHONPATH"
  let pythonPath := ayxgSource ++ "/python:" ++ cwd.toString ++
    (priorPythonPath.map (":" ++ ·) |>.getD "")
  let python ← match ← IO.getEnv "WRUH_PYTHON" with
    | some path => pure path
    | none =>
      match ← IO.getEnv "GHOT_NIX_ANGR_ROOT" with
      | some root => pure (root ++ "/bin/python3")
      | none => pure "python3"
  let child ← IO.Process.spawn {
    cmd := python
    args := #["-m", "extractor.lean_equanimity_worker"] ++ workerArgs
    stdin := .piped
    stdout := .piped
    stderr := .inherit
    env := #[("PYTHONPATH", some pythonPath)]
  }
  let inventory ← readJson child.stdout
  if (← stringField inventory "kind") != "inventory" then
    throw (IO.userError "Equanimity worker did not return an inventory")
  let declarations ← checked (field inventory "declarations")
  let Γ ← checked (do
    let records ← declarations.getArr?
    records.toList.mapM parseDecl)
  let architecture ← checked (field inventory "architecture")
  let (extraction, roots) ← runSites Γ child.stdin child.stdout
    declarations architecture inventory #[]
  child.stdin.putStrLn ((Json.mkObj [("op", toJson "quit")]).compress)
  child.stdin.flush
  let status ← child.wait
  if status != 0 then throw (IO.userError s!"Equanimity worker exited with status {status}")
  let document ← checked (bundleJson inventory extraction roots)
  IO.FS.writeFile (System.FilePath.mk outputPath) (document.compress ++ "\n")

end Wruh.EquanimityMain

def main (args : List String) : IO UInt32 := do
  Wruh.EquanimityMain.run args
  pure 0
