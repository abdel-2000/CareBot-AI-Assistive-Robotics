"""Test V5: cervello ADK con un LLM FINTO (nessun Ollama, nessuna rete).

Il finto LLM chiama lo strumento scelto dal test, poi risponde con un testo.
Serve google-adk installato in carebot_venv; se manca, i test vengono saltati.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types
    HAVE_ADK = True
except ImportError:  # pragma: no cover
    HAVE_ADK = False

from carebot import build, load_config  # noqa: E402
import carebot  # noqa: E402
# i test delle versioni precedenti non usano la conferma dell'utente (R9): la provano i test V6.1
carebot.CONFIG_OVERRIDES["safety"] = {"require_confirmation": False}
from protocols.messages import Message  # noqa: E402

if HAVE_ADK:
    from brain.llm_brain import LLMBrain

    class ScriptedLlm(BaseLlm):
        """1a chiamata: usa lo strumento `tool` (se c'è). 2a chiamata: risponde con il risultato visto."""
        tool: str | None = None
        seen: list = []

        async def generate_content_async(self, llm_request, stream=False):
            last = llm_request.contents[-1].parts[-1]
            if last.function_response is not None:
                self.seen.append(dict(last.function_response.response or {}))
                text = f"fatto: {last.function_response.response}"
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
            elif self.tool and self.tool.startswith("SAY:"):
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=self.tool[4:])]))
            elif self.tool and self.tool.startswith("TEXT:"):
                text = '{"tool": "%s"}' % self.tool[5:]
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
            elif self.tool == "THINK":
                parts = [types.Part(text="Okay, the user said... ragionamento lungo", thought=True),
                         types.Part(text="Ciao a te.")]
                yield LlmResponse(content=types.Content(role="model", parts=parts))
            elif self.tool:
                call = types.FunctionCall(name=self.tool, args={})
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))
            else:
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="Ciao! Come stai?")]))


def make(tool, cfg=None):
    lines = []
    bus = build(cfg or load_config(), say=lambda w, t: lines.append((w, t)), log=False)
    llm = ScriptedLlm(model="finto", tool=tool, seen=[])
    brain = LLMBrain(bus, llm, say=lambda w, t: lines.append((w, t)))
    return brain, bus, llm, lines


@unittest.skipUnless(HAVE_ADK, "google-adk non installato")
class TestBrainV5(unittest.TestCase):
    def test_free_language_starts_safe_task(self):
        brain, bus, llm, _ = make("start_drinking_task")
        brain.chat("ho la bocca secca", "it")          # nessuna parola chiave: decide l'LLM
        self.assertEqual(brain.tools.calls, ["start_drinking_task"])
        self.assertEqual(llm.seen[-1]["status"], "done")
        self.assertEqual(len(bus.agents["execution"].backend.executed), 28)

    def test_safety_still_applies(self):
        cfg = copy.deepcopy(load_config())
        cfg["scene"]["objects"] = {}                    # niente bicchiere
        brain, bus, llm, _ = make("start_drinking_task", cfg)
        brain.chat("dammi da bere", "it")
        self.assertEqual(llm.seen[-1]["status"], "failed")
        self.assertEqual(llm.seen[-1]["failed_step"], "perception")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_question_about_table_does_not_move(self):
        brain, bus, llm, _ = make("look_at_table")
        brain.chat("hai trovato il bicchiere?", "it")
        self.assertEqual(llm.seen[-1]["status"], "ok")
        self.assertEqual(llm.seen[-1]["glasses"][0]["type"], "water")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_check_person(self):
        brain, _, llm, _ = make("check_person")
        brain.chat("mi vedi?", "it")
        self.assertEqual(llm.seen[-1]["status"], "ok")
        self.assertIn("distance_cm", llm.seen[-1])

    def test_stop(self):
        brain, bus, llm, _ = make("stop_robot")
        brain.chat("aspetta, fermati", "it")
        self.assertEqual(brain.tools.calls, ["stop_robot"])   # stop deterministico, senza LLM
        self.assertTrue(bus.agents["execution"].backend.stopped)

    def test_small_talk_uses_no_tools(self):
        brain, bus, _, lines = make(None)
        reply = brain.chat("ciao", "it")
        self.assertEqual(reply, "Ciao! Come stai?")
        self.assertEqual(brain.tools.calls, [])
        self.assertIn(("CareBot (LLM)", "Ciao! Come stai?"), lines)

    def test_reply_is_spoken_in_user_language(self):
        spoken = []
        bus = build(load_config(), say=lambda w, t: None, log=False)
        brain = LLMBrain(bus, ScriptedLlm(model="finto", tool=None, seen=[]),
                         speaker=lambda t, l: spoken.append((l, t)), say=lambda w, t: None)
        brain.chat("bonjour", "fr")
        self.assertEqual(spoken, [("fr", "Ciao! Come stai?")])


    def test_written_tool_call_is_executed_once_and_never_read(self):
        brain, bus, _, lines = make("TEXT:start_drinking_task")
        reply = brain.chat("yes", "it")
        self.assertEqual(reply, "Hai bevuto 2 sorsi. Ho rimesso il bicchiere al suo posto.")
        self.assertEqual(brain.tools.calls, ["start_drinking_task"])     # una volta sola
        self.assertEqual(len(bus.agents["execution"].backend.executed), 28)
        self.assertNotIn("{", " ".join(t for _, t in lines))

    def test_written_look_at_table(self):
        brain, bus, _, _ = make("TEXT:look_at_table")
        reply = brain.chat("hai trovato il bicchiere?", "it")
        self.assertTrue(reply.startswith("Vedo: water ("))
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_written_call_keeps_safety(self):
        cfg = copy.deepcopy(load_config())
        cfg["scene"]["objects"] = {}
        brain, bus, _, _ = make("TEXT:start_drinking_task", cfg)
        self.assertTrue(brain.chat("sì", "it").startswith("Mi dispiace"))
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_unknown_json_is_never_spoken(self):
        from brain.llm_brain import text_tool_call
        self.assertIsNone(text_tool_call('{"tool": "apri_porta"}', {"look_at_table"}))
        brain, _, _, _ = make("TEXT:apri_porta")
        self.assertEqual(brain.chat("ciao", "it"), "Scusa, puoi ripetere?")

    def test_drink_request_without_tool_gets_honest_confirmation(self):
        brain, bus, _, _ = make(None)       # l'LLM risponde senza usare strumenti
        reply = brain.chat("voglio bere", "it")
        self.assertEqual(reply, "Vuoi che ti porti il bicchiere d'acqua adesso? Dimmi sì.")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_false_claim_after_yes_is_replaced_and_yes_starts_task(self):
        brain, bus, _, _ = make("SAY:Ok, porto l'acqua!")    # l'LLM dice di agire ma non lo fa
        self.assertEqual(brain.chat("sì", "it"), "Vuoi che ti porti il bicchiere d'acqua adesso? Dimmi sì.")
        self.assertEqual(bus.agents["execution"].backend.executed, [])
        self.assertEqual(brain.chat("sì", "it"), "Hai bevuto 2 sorsi. Ho rimesso il bicchiere al suo posto.")   # conferma -> compito vero
        self.assertEqual(len(bus.agents["execution"].backend.executed), 28)

    def test_yes_after_llm_offer_starts_task(self):
        brain, bus, _, _ = make("SAY:Ciao! Posso portarti dell'acqua?")
        brain.chat("voglio avere", "it")                         # Whisper ha capito male
        self.assertTrue(brain.pending_offer)
        self.assertEqual(brain.chat("sì", "it"), "Hai bevuto 2 sorsi. Ho rimesso il bicchiere al suo posto.")
        self.assertFalse(brain.pending_offer)

    def test_no_after_offer_does_not_move(self):
        brain, bus, _, _ = make("SAY:Posso portarti dell'acqua?")
        brain.chat("ciao", "it")
        brain.chat("no, dopo", "it")
        self.assertFalse(brain.pending_offer)
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_yes_without_offer_goes_to_llm(self):
        brain, bus, llm, _ = make(None)
        brain.chat("sì", "it")
        self.assertEqual(bus.agents["execution"].backend.executed, [])

    def test_v6_similar_stop_word_and_resume(self):
        brain, bus, llm, _ = make("start_drinking_task")
        self.assertEqual(brain.chat("Pasta!", "it"), "Mi sono fermato. Il robot è al sicuro.")
        self.assertTrue(bus.agents["orchestrator"].safety.latched)
        brain.chat("voglio bere", "it")                       # l'LLM prova: il blocco lo ferma
        self.assertEqual(bus.agents["execution"].backend.executed, [])
        self.assertEqual(llm.seen[-1]["failed_step"], "safety")
        self.assertEqual(brain.chat("riprendi", "it"), "Va bene, posso muovermi di nuovo.")
        self.assertFalse(bus.agents["orchestrator"].safety.latched)

    def test_v6_llm_has_no_unlock_tool(self):
        brain, _, _, _ = make(None)
        names = {f.__name__ for f in brain.tools.as_list()}
        self.assertFalse(names & {"resume", "reset", "unlock", "resume_robot"})

    def test_v6_yes_after_completed_task_needs_explicit_request(self):
        brain, bus, _, _ = make("SAY:Posso aiutarti a bere?")
        bus.send(Message("x", "orchestrator", "start_task", {"task": "drink_water", "explicit": True}))
        n = len(bus.agents["execution"].backend.executed)
        brain.chat("grazie", "it")                              # l'LLM fa un'offerta ambigua
        reply = brain.chat("sì", "it")                          # conferma = esplicita: è permessa
        # V9.1: è la SECONDA bevuta e i sorsi si contano per compito: dopo la prima il livello è a 72,8 mm,
        # a 32 gradi l'acqua non arriva più al labbro -> risposta onesta
        self.assertEqual(reply, "L'acqua non è arrivata alla bocca: nel bicchiere ce n'è troppo poca."
                                " Ho rimesso il bicchiere al suo posto.")
        self.assertGreater(len(bus.agents["execution"].backend.executed), n)

    def test_stop_never_depends_on_llm(self):
        brain, bus, llm, _ = make("start_drinking_task")   # anche se l'LLM volesse fare altro
        reply = brain.chat("basta, fermati!", "it")
        self.assertEqual(brain.tools.calls, ["stop_robot"])
        self.assertTrue(bus.agents["execution"].backend.stopped)
        self.assertEqual(llm.seen, [])                     # l'LLM non è nemmeno stato chiamato
        self.assertEqual(reply, "Mi sono fermato. Il robot è al sicuro.")

    def test_thought_parts_are_not_spoken(self):
        brain, _, _, lines = make("THINK")
        self.assertEqual(brain.chat("ciao", "it"), "Ciao a te.")
        self.assertNotIn("ragionamento", " ".join(t for _, t in lines))

    def test_italian_question_without_keywords_is_italian(self):
        from agents.conversation_agent import guess_lang, match
        self.assertEqual(guess_lang("hai trovato il bicchiere?", match("hai trovato il bicchiere?")[1], "it"), "it")
        self.assertEqual(guess_lang("xyz?", None, "it"), "it")

    def test_think_block_is_removed(self):
        self.assertEqual(LLMBrain.clean("<think>la persona ha sete...</think>\nEcco l'acqua."), "Ecco l'acqua.")
        self.assertEqual(LLMBrain.clean("ragiono...</think> Va bene."), "Va bene.")
        self.assertEqual(LLMBrain.clean("Ciao!"), "Ciao!")


if __name__ == "__main__":
    unittest.main()
