"""Test V6.1: cervello LLM + conferma dell'utente (R9) e comandi non autorizzati (R10).
LLM FINTO (nessun Ollama). Saltati se google-adk non è installato."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from carebot import build, load_config  # noqa: E402
from test_v5_brain import HAVE_ADK  # noqa: E402

if HAVE_ADK:
    from brain.llm_brain import LLMBrain
    from test_v5_brain import ScriptedLlm


def make(tool):
    cfg = copy.deepcopy(load_config())
    cfg["safety"]["require_confirmation"] = True
    bus = build(cfg, say=lambda w, t: None, log=False)
    llm = ScriptedLlm(model="finto", tool=tool, seen=[])
    return LLMBrain(bus, llm, say=lambda w, t: None), bus, llm


@unittest.skipUnless(HAVE_ADK, "google-adk non installato")
class TestBrainConfirmation(unittest.TestCase):
    def test_llm_prepares_but_only_person_confirms(self):
        brain, bus, llm = make("start_drinking_task")
        reply = brain.chat("ho la bocca secca", "it")
        self.assertIn("Confermi?", reply)
        self.assertEqual(bus.agents["execution"].backend.executed, [])        # niente si muove
        calls_before = len(llm.seen)
        self.assertEqual(brain.chat("sì", "it"), "Hai bevuto 2 sorsi. Ho rimesso il bicchiere al suo posto.")
        self.assertEqual(len(bus.agents["execution"].backend.executed), 28)
        self.assertEqual(len(llm.seen), calls_before)                         # il "sì" non passa dall'LLM

    def test_no_cancels_without_llm(self):
        brain, bus, _ = make("start_drinking_task")
        brain.chat("voglio bere", "it")
        self.assertEqual(brain.chat("no", "it"), "Va bene, non mi muovo.")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_llm_has_no_confirm_execute_or_unlock_tool(self):
        brain, _, _ = make(None)
        names = {f.__name__ for f in brain.tools.as_list()}
        self.assertEqual(names, {"start_drinking_task", "stop_robot", "look_at_table",
                                 "check_person", "get_robot_state"})

    def test_written_json_execute_is_ignored(self):
        brain, bus, _ = make("TEXT:execute")
        self.assertEqual(brain.chat("ciao", "it"), "Scusa, puoi ripetere?")
        self.assertEqual(bus.agents["execution"].backend.executed, [])


if __name__ == "__main__":
    unittest.main()
