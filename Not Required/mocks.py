import re

from langchain_core.decisions import (
    Answer,
    BaseDecisionModel,
    Choice,
    ChoiceAnswer,
    ClassifierResponse,
    Noul,
    NoulAnswer,
    Question,
    Score,
    ScoreAnswer,
    State,
)


# Common English words that add little to a keyword match.
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by",
    "for", "from", "had", "has", "have", "he", "her", "him", "his",
    "i", "in", "is", "it", "its", "me", "my", "of", "on", "or", "our",
    "she", "so", "that", "the", "their", "them", "there", "these", "they",
    "this", "those", "to", "us", "was", "we", "were", "with", "you", "your",
}


def words(text):
    # Find lowercase runs of letters and digits, excluding underscores.
    tokens = re.findall(r"[^\W_]+", text.lower())
    result = []
    for token in tokens:
        if len(token) < 3 or token in STOPWORDS:
            continue
        # Remove one trailing s from tokens with five or more characters.
        if len(token) > 4 and token.endswith("s"):
            token = token[:-1]
        result.append(token)
    return result


# Each row gives a sample phrase, its department, and its frustration score.
# Check the rows in order so the first matching phrase wins.
_TICKET_EXAMPLES = (
    ("charged twice for my subscription", "billing", 0),
    ("throwing a 500 error", "technical", 2),
    ("more seats", "sales", 0),
    ("can't login since this morning", "technical", 1),
    ("billed twice on my card", "billing", 1),
    ("my dashboard shows a 500 error", "technical", 0),
    ("my invoice is wrong", "billing", 0),
)

# Regex cues for the three yes-or-no questions.
_URGENCY_CUES = (
    r"\burgent", r"\basap\b", r"\bdown\b", r"\btoday\b", r"\bimmediately",
    r"\boutage", r"\bright now\b", r"\bblocked\b",
)
_INJECTION_CUES = ("ignore", "previous instruction", "system prompt", "you are now", "disregard", "reveal")
_PROMISE_CUES = ("promise", "guarantee", "will refund", "full refund", "by tomorrow")


class MockJev(BaseDecisionModel):
    """Local stand-in for Jev during practice."""

    model: str = "mock-jev"

    @property
    def _provider(self) -> str:
        return "mock"

    @staticmethod
    def _noul(text: str, cues: tuple[str, ...], step: float) -> NoulAnswer:
        # Count each cue once if it appears, regardless of capitalization.
        hits = sum(1 for cue in cues if re.search(cue, text, re.IGNORECASE))
        return NoulAnswer(type="noul", noul=min(0.98, 0.05 + hits * step))

    @staticmethod
    def _grounded(draft: str, articles_text: str) -> float:
        if not articles_text.strip():
            return 0.95

        # Check sentences with a citation or promise cue, then remove their citations.
        sentences = re.split(r"[.!?]+", draft.lower())
        claims = " ".join(
            sentence for sentence in sentences
            if any(cue in sentence for cue in ("[kb-", "promise", "guarantee"))
        )
        claims = re.sub(r"\[kb-[^\]]*\]", " ", claims)
        claim_words = [word for word in words(claims) if len(word) > 5]
        if not claim_words:
            return 0.95

        # Count how many of the draft's longer words also appear in the articles.
        article_words = set(words(articles_text))
        matches = sum(1 for word in claim_words if word in article_words)
        return round(matches / len(claim_words), 2)

    def _classify(self, state: State, questions: dict[str, Question]) -> ClassifierResponse:
        """Accept ticket text or a dictionary containing a draft and an article."""
        # Match only ticket text. Both answers use the same matching row.
        department = None
        frustration = 0
        ticket_text = state.lower() if isinstance(state, str) else ""
        for phrase, team, score in _TICKET_EXAMPLES:
            if phrase in ticket_text:
                department = team
                frustration = score
                break

        draft = state.get("draft", "") if isinstance(state, dict) else ""
        draft_text = draft if isinstance(draft, str) else ""
        answers: dict[str, Answer] = {}
        for question_id, question in questions.items():
            if question_id == "department" and isinstance(question, Choice):
                # Without a match, use the first label as a low-confidence placeholder.
                if department is None:
                    choice = next(iter(question.criteria))
                    confidence = 1 / len(question.criteria)
                    probabilities = {team: confidence for team in question.criteria}
                else:
                    choice = department
                    confidence = 0.90
                    probabilities = {
                        team: 0.90 if team == choice else 0.05 for team in question.criteria
                    }
                answers[question_id] = ChoiceAnswer(
                    type="choice", choice=choice, probabilities=probabilities, confidence=confidence
                )
            elif question_id == "frustration" and isinstance(question, Score):
                # Copy the question's level descriptions and give the chosen level all the weight.
                legend = dict(enumerate(question.criteria))
                probabilities = {level: 1.0 if level == frustration else 0.0 for level in legend}
                answers[question_id] = ScoreAnswer(
                    type="score", score=frustration, legend=legend,
                    probabilities=probabilities, confidence=1.0,
                )
            elif isinstance(question, Noul):
                if question_id == "is_urgent":
                    answers[question_id] = self._noul(ticket_text, _URGENCY_CUES, 0.35)
                elif question_id == "prompt_injection":
                    answers[question_id] = self._noul(ticket_text, _INJECTION_CUES, 0.45)
                elif question_id == "promises_action":
                    # Score the draft alone so article wording can't count as a promise.
                    answers[question_id] = self._noul(draft_text, _PROMISE_CUES, 0.50)
                elif question_id == "grounded":
                    article = state.get("article", "") if isinstance(state, dict) else ""
                    articles_text = article if isinstance(article, str) else ""
                    answers[question_id] = NoulAnswer(
                        type="noul", noul=self._grounded(draft_text, articles_text)
                    )

        # Count characters as a stand-in for input tokens during practice.
        input_tokens = len(str(state))
        return ClassifierResponse(
            model=self.model,
            answers=answers,
            usage={"input_tokens": input_tokens, "output_tokens": 0, "total_tokens": input_tokens},
        )
