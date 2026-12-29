"""Negation guard: a negated order is acknowledged as a hold and nothing on the spacecraft moves."""
from __future__ import annotations

from dataclasses import asdict

import pytest

from server import crew
from server.orders import negated_order
from test_helios import ctx, keys, open_session, say, settings  # noqa: F401 (fixtures)

NEGATED = [
    ("Do not build the adapter", "lioh"),
    ("Don't rig the LiOH bypass", "lioh"),
    ("Don’t build the adapter", "lioh"),
    ("dont rig it", "order"),
    ("Never install that filter", "lioh"),
    ("Hold off on the adapter", "lioh"),
    ("Wait on the adapter", "lioh"),
    ("No adapter", "lioh"),
    ("Do not, under any circumstances, build the adapter", "lioh"),
    ("Build the adapter. No, belay that.", "lioh"),
    ("Build the adapter, not yet.", "lioh"),
    ("Build the adapter. Actually, don't.", "lioh"),
    ("Claire, I don't want you to build the adapter", "lioh"),
    ("Ne construisez pas l'adaptateur", "lioh"),
    ("Claire, n'installez pas l'adaptateur pour les cartouches", "lioh"),
    ("Construis pas l'adaptateur", "lioh"),
    ("Hold off on the fuel cell purge", "purge"),
    ("Cancel the burn", "burn"),
    ("Abort the burn", "burn"),
    ("Stand down on the TEI burn", "burn"),
    ("Belay the burn", "burn"),
    ("Not yet on the burn", "burn"),
    ("no go on the burn", "burn"),
    ("Annulez l'allumage", "burn"),
    ("Scrub the burn", "burn"),
    ("Postpone the TEI burn", "burn"),
    ("Delay the burn", "burn"),
    ("Forget the adapter", "lioh"),
    ("Leave the adapter alone", "lioh"),
    ("Keep your hands off that bypass", "lioh"),
    ("Instead of building the adapter, seal the hatch", "lioh"),
    ("Should we build the adapter? Negative.", "lioh"),
    ("Laisse tomber l'adaptateur", "lioh"),
    ("Do not. Build the adapter.", "lioh"),
    ("Don't... build the adapter", "lioh"),
    ("Never. Rig the bypass.", "lioh"),
    ("We shouldn't build the adapter", "lioh"),
    ("We mustn't burn yet", "burn"),
    ("Build the adapter? Not a chance.", "lioh"),
    ("Rig the adapter. Absolutely not.", "lioh"),
    ("Stop.", "order"),
]
AFFIRMATIVE = [
    "Build the LiOH adapter now",
    "Claire, don't panic. Build the adapter.",
    "Don't worry, rig the bypass",
    "Don't forget to build the adapter",
    "Don't wait, isolate C manifold",
    "No, isolate Manifold C",
    "Negative, FIDO. Isolate Quad Charlie.",
    "We have no adapter, build one",
    "The adapter isn't rigged, rig it",
    "Stop venting, build the adapter",
    "Claire, respire. Construis l'adaptateur pour les cartouches.",
    "Ne vous inquiétez pas, construisez l'adaptateur",
    "Are you go or no-go for TEI?",
    "Helios, êtes-vous prêts pour l'allumage TEI ?",
    "EECOM, what do I do?",
    "FIDO, what's the burn window? No rush.",
    "FIDO, I don't copy your burn numbers.",
    "I can't hear you, say the burn code",
    "Why don't you just build the adapter",
    "Rig the non-standard adapter",
    "Claire, no time to waste, build the adapter",
    "Stop the CO2 rising by rigging the adapter",
    "We can't wait to build the adapter",
    "Claire, no, build the scrubber adapter",
    "Rig the scrubber to stop the CO2",
    "Why not build the adapter?",
    "Shouldn't we build the adapter?",
    "No! Build the adapter!",
    "Negative. Build the adapter.",
    "Don't worry. Build the adapter.",
]


@pytest.mark.parametrize("text, target", NEGATED)
def test_negated_orders_are_recognised(text, target):
    assert negated_order(text) == target


@pytest.mark.parametrize("text", AFFIRMATIVE)
def test_affirmative_orders_are_not_held(text):
    assert negated_order(text) == ""


async def capcom(ctx, sid):
    s, wire = await open_session(ctx, sid=sid)
    await say(s, "CAPCOM")
    wire.clear()
    return s, wire


def state(s) -> dict:
    return asdict(s.craft)


@pytest.mark.parametrize(
    "order, ack",
    [
        ("Do not build the adapter", "Copy Flight, holding off on the LiOH adapter — state unchanged."),
        ("Don't rig the LiOH bypass", "Copy Flight, holding off on the LiOH adapter — state unchanged."),
        ("Hold off on the fuel cell purge", "Copy Flight, holding off on the fuel cell purge — state unchanged."),
        ("Cancel the burn", "Copy Flight, holding off on the TEI burn — state unchanged."),
    ],
)
async def test_capcom_acknowledges_the_hold_and_leaves_the_spacecraft_alone(ctx, order, ack):
    s, wire = await capcom(ctx, "CA-hold")
    before = state(s)
    await say(s, order)
    assert wire.texts() == ack
    assert state(s) == before and not s.craft.scrubber_rigged and not s.craft.capcom_go
    assert not ctx.store.events(s.session_id, "action")


async def test_a_hold_is_acknowledged_on_the_agc_loop_too(ctx):
    s, wire = await capcom(ctx, "CA-agc-hold")
    await keys(s, "4")
    before = state(s)
    wire.clear()
    await say(s, "Do not build the adapter")
    assert wire.texts() == "Copy Flight, holding off on the LiOH adapter — state unchanged." and state(s) == before


async def test_cancel_the_burn_withholds_the_crew_go_even_with_the_scrubber_rigged(ctx):
    s, _ = await capcom(ctx, "CA-nogo")
    await say(s, "Build the LiOH adapter now")
    assert s.craft.scrubber_rigged and s.craft.co2_rate < 0  # the affirmative order still flies
    await say(s, "Cancel the burn")
    assert not s.craft.capcom_go
    await say(s, "Claire, are you go for TEI?")
    assert s.craft.capcom_go


async def test_negated_french_order_is_answered_in_french_without_touching_stress(ctx):
    s, wire = await capcom(ctx, "CA-fr")
    before = state(s)
    await say(s, "Claire, ne construisez pas l'adaptateur", lang="fr-FR")
    assert wire.texts() == "Compris, FLIGHT. On ne touche pas à l'adaptateur — rien ne change."
    assert state(s) == before and s.claire_rattled


async def test_a_negated_first_call_is_held_and_claire_still_makes_first_contact_later(ctx):
    s, wire = await open_session(ctx, sid="CA-first-hold")
    wire.clear()
    await say(s, "CAPCOM, do not build the adapter")
    assert "holding off on the LiOH adapter" in wire.texts() and not s.craft.scrubber_rigged
    await say(s, "CAPCOM, report")
    assert "we have a problem" in wire.texts()


async def test_an_llm_never_paraphrases_a_hold(ctx):
    class Boom:
        provider = "openai"

        def stream(self, *a):
            raise AssertionError("a hold must be scripted")

    s, wire = await capcom(ctx, "CA-llm")
    ctx.engine = Boom()
    await say(s, "Do not build the adapter")
    assert "state unchanged" in wire.texts()


async def test_scenario_02_holds_leave_the_manifold_and_the_quads_alone(ctx):
    s, wire = await open_session(ctx, sid="CA-rcs-hold", customParameters={"scenario": "2"})
    before = state(s)
    wire.clear()
    for order in ("Do not isolate Charlie", "Hold off on Manifold C", "Don't shut manifold alpha", "Cancel that isolation"):
        await say(s, order)
    assert state(s) == before
    assert "holding off on Manifold C isolation — state unchanged" in wire.texts()
    await say(s, "Isolate Manifold C")
    assert s.craft.manifold_c_isolated


async def test_a_negation_split_off_by_a_loop_switch_still_holds(ctx):
    s, wire = await capcom(ctx, "CA-switch-hold")
    await say(s, "EECOM, status")
    wire.clear()
    await say(s, "Do not go tell the crew to rig the adapter")
    assert not s.craft.scrubber_rigged and "state unchanged" in wire.texts()


def test_intent_is_hold_on_every_voice_loop():
    for loop in (1, 2, 3):
        assert crew.classify(loop, "Cancel the burn", {"scenario": 1}) == "hold"
        assert crew.classify(loop, "Do not isolate Charlie", {"scenario": 2}) == "hold"


def test_scenario_01_question_about_adapter_does_not_mutate_spacecraft():
    assert crew.classify(3, "Should we build the adapter?", {"scenario": 1}) == "status"
    assert crew.classify(3, "Do we need the LiOH adapter?", {"scenario": 1}) == "status"
    assert crew.classify(3, "Are you go for TEI?", {"scenario": 1}) == "go"
    assert crew.classify(3, "Build the LiOH adapter now", {"scenario": 1}) == "rig"
