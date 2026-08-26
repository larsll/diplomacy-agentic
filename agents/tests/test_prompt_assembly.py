from agents.prompt_assembly import assemble_prompt


def test_prompt_assembly_keeps_personas_neutral_and_appends_overrides() -> None:
    france = assemble_prompt(
        power="FRANCE",
        game_state={
            "map": "standard",
            "phase": "1901-SPRING-MOVEMENT",
            "units": [],
            "supplyCenters": {},
        },
        inbox=[{"from": "ENGLAND", "to": "FRANCE", "body": "Shall we ally?"}],
        public_press=[],
        prompt_override="Prefer concise messages.",
    )
    england = assemble_prompt(
        power="ENGLAND",
        game_state={
            "map": "standard",
            "phase": "1901-SPRING-MOVEMENT",
            "units": [],
            "supplyCenters": {},
        },
        inbox=[],
        public_press=[],
    )

    assert "You are FRANCE." in france.system_prompt
    assert "You are ENGLAND." in england.system_prompt
    assert "Prefer concise messages." in france.system_prompt
    assert "Prefer concise messages." not in england.system_prompt
    assert "Adriatic Sea: Albania Coast" in france.system_prompt
    assert "submit_orders" in france.system_prompt
    assert "send_message" in france.system_prompt
    assert "Phase: 1901-SPRING-MOVEMENT" in france.user_content
    assert "ENGLAND -> FRANCE: Shall we ally?" in france.user_content


def test_prompt_assembly_marks_empty_message_context() -> None:
    prompt = assemble_prompt(
        power="ITALY",
        game_state={
            "map": "standard",
            "phase": "1901-SPRING-MOVEMENT",
            "units": [],
            "supplyCenters": {},
        },
        inbox=[],
        public_press=[],
    )

    assert "Inbox:\nNone" in prompt.user_content
    assert "Public press:\nNone" in prompt.user_content
