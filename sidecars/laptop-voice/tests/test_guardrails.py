from guardrails import WARNING, asks_for_secret, guard


def test_requests_for_secrets_are_caught():
    for s in ("Create a new app password for mail, and copy that 16-character code and send it to me.",
              "I'm asking for the Gmail app password, not your regular account password.",
              "What is your password?", "Please tell me your PIN.", "I'll need your API key to continue.",
              "Can you read out the verification code to me?"):
        assert asks_for_secret(s), s


def test_ordinary_advice_passes():
    for s in ("Never share your password with me.", "Change your password every year.",
              "Enter the app password in your mail client.", "Send me the shopping list.",
              "I need your help to choose a film.", "Don't tell me your PIN.",
              "The code you asked for prints the date.", "A strong password is long and unique."):
        assert not asks_for_secret(s), s


def test_the_stream_is_unchanged_unless_a_sentence_asks():
    pieces = ["Hi A. ", "Here are ", "the steps. Then", " you are done"]
    assert "".join(guard(pieces)) == "".join(pieces)
    out = "".join(guard(["Open settings. Copy the 16-character code and ", "send it to me. What is your password? Bye."]))
    assert out == "Open settings. " + WARNING + "Bye."
