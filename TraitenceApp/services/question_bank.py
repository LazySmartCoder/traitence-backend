"""Parse the Traitence master question bank text file into structured data.

The parser is deliberately conservative: it never rewrites question wording or
options. Scoring indicators such as ``(R)``/``(P)`` are removed from the visible
text only after being recorded as structured flags. Objective answer keys are
resolved and audited against the supplied options; unresolved or ambiguous keys
are reported as issues and the affected items are deactivated rather than
silently changed.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

MODULE_RE = re.compile(r'^MODULE\s+(\d+)\s*[—–-]\s*(.+?)\s*\(([^)]+)\)\s*$')
QUESTION_RE = re.compile(r'^(\d+)\.\s+(.*)$')
KEY_ITEM_RE = re.compile(r'^(\d+)\s+(.*)$')
MARKER_RE = re.compile(r'\s*\((R|P)\)\s*$', re.IGNORECASE)

NOTE_PREFIXES = (
    'KEY',
    'Scoring:',
    'Review:',
    'Report ',
    'Separate ',
    'Higher scores',
    'Answer for',
    'Questions ',
    'IMPLEMENTATION',
    'TRAITENCE',
    '20 modules.',
    'STANDARD OPTIONS',
)

ORDINAL_OPTIONS = {
    'first option': 1,
    'second option': 2,
    'third option': 3,
    'fourth option': 4,
    'fifth option': 5,
}

STANDARD_LIKERT = [
    'Strongly disagree',
    'Disagree',
    'Neither agree nor disagree',
    'Agree',
    'Strongly agree',
]

INTEREST_LIKERT = [
    'Strongly dislike',
    'Dislike',
    'Neutral',
    'Like',
    'Strongly like',
]


def is_note_line(line: str) -> bool:
    return line.startswith(NOTE_PREFIXES)


def is_key_line(line: str) -> bool:
    return line.startswith('KEY')


def _strip_marker(text: str) -> tuple[str, list[str]]:
    markers: list[str] = []
    while True:
        match = MARKER_RE.search(text)
        if not match:
            break
        markers.append(match.group(1).upper())
        text = text[: match.start()].rstrip()
    return text, markers


def _parse_key_line(line: str) -> dict[int, str]:
    """Parse a ``KEY: 1 X; 2 Y; ...`` line into ``{order: key}``."""
    _, _, payload = line.partition(':')
    key_map: dict[int, str] = {}
    for chunk in payload.split(';'):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = KEY_ITEM_RE.match(chunk)
        if not match:
            continue
        order = int(match.group(1))
        value = match.group(2).strip().rstrip('.').strip()
        key_map[order] = value
    return key_map


def resolve_key_to_option(
    key: str,
    option_texts: list[str],
) -> tuple[Optional[int], str]:
    """Resolve an answer key string to a zero-based option index.

    Returns ``(index, method)`` where method is one of ``exact``, ``ordinal``,
    ``substring`` or ``unresolved``. Ambiguity is reported by returning ``None``
    with method ``ambiguous``.
    """
    if not option_texts:
        return None, 'unresolved'

    normalized_key = key.strip().rstrip('.').strip()
    key_lower = normalized_key.lower()

    ordinal = ORDINAL_OPTIONS.get(key_lower)
    if ordinal is not None:
        index = ordinal - 1
        if 0 <= index < len(option_texts):
            return index, 'ordinal'
        return None, 'unresolved'

    for index, option in enumerate(option_texts):
        if option.strip().lower() == key_lower:
            return index, 'exact'

    numeric_key = re.sub(r'[^0-9.]', '', key_lower)
    if numeric_key:
        numeric_indexes = []
        for index, option in enumerate(option_texts):
            option_numeric = re.sub(r'[^0-9.]', '', option.lower())
            if option_numeric and option_numeric == numeric_key:
                numeric_indexes.append(index)
        if len(numeric_indexes) == 1:
            return numeric_indexes[0], 'exact'

    substring_indexes = [
        index
        for index, option in enumerate(option_texts)
        if key_lower and key_lower in option.strip().lower()
    ]
    if len(substring_indexes) == 1:
        return substring_indexes[0], 'substring'
    if len(substring_indexes) > 1:
        return None, 'ambiguous'

    reverse_indexes = [
        index
        for index, option in enumerate(option_texts)
        if option.strip().lower() and option.strip().lower() in key_lower
    ]
    if len(reverse_indexes) == 1:
        return reverse_indexes[0], 'substring'
    if len(reverse_indexes) > 1:
        return None, 'ambiguous'

    return None, 'unresolved'


@dataclass
class ParsedOption:
    order: int
    text: str
    value: Optional[int] = None
    is_correct: Optional[bool] = None


@dataclass
class ParsedQuestion:
    order: int
    text: str
    question_type: str
    is_reverse_scored: bool = False
    is_preference: bool = False
    is_active: bool = True
    exclusion_reason: str = ''
    options: list[ParsedOption] = field(default_factory=list)
    markers: list[str] = field(default_factory=list)
    source_line: int = 0


@dataclass
class ParsedDimension:
    name: str
    order: int
    questions: list[ParsedQuestion] = field(default_factory=list)
    scoring_kind: str = 'likert'
    scale_label: str = ''
    notes: list[str] = field(default_factory=list)


@dataclass
class ParsedModule:
    order: int
    display_code: str
    slug: str
    title: str
    standard_instructions: str = ''
    notes: list[str] = field(default_factory=list)
    key_map: dict[int, str] = field(default_factory=dict)
    dimensions: list[ParsedDimension] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)

    @property
    def questions(self) -> list[ParsedQuestion]:
        result: list[ParsedQuestion] = []
        for dimension in self.dimensions:
            result.extend(dimension.questions)
        return result


@dataclass
class ParsedQuestionBank:
    version: str
    source_file: str
    checksum: str
    modules: list[ParsedModule] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)

    @property
    def total_questions(self) -> int:
        return sum(len(module.questions) for module in self.modules)


def _finalize_dimension(dimension: ParsedDimension, module: ParsedModule) -> None:
    name_lower = dimension.name.lower()
    question_types = {question.question_type for question in dimension.questions}

    if 'open-ended' in name_lower or question_types == {'open_ended'}:
        dimension.scoring_kind = 'open_ended'
        dimension.scale_label = ''
        dimension.notes.append(
            'Rubric-based evaluation; no fixed answer key. Results remain '
            'pending until a configured evaluator scores them.'
        )
        return

    if question_types == {'mcq'}:
        dimension.scoring_kind = 'objective'
        dimension.scale_label = 'objective'
        return

    if 'interests' in name_lower:
        dimension.scoring_kind = 'interest'
        dimension.scale_label = 'interest'
        for question in dimension.questions:
            question.options = [
                ParsedOption(order=index + 1, text=label, value=index + 1)
                for index, label in enumerate(INTEREST_LIKERT)
            ]
        return

    if 'preference' in name_lower or question_types == {'preference'}:
        dimension.scoring_kind = 'preference'
        dimension.scale_label = 'standard'
        for question in dimension.questions:
            question.is_preference = True
            question.options = [
                ParsedOption(order=index + 1, text=label, value=index + 1)
                for index, label in enumerate(STANDARD_LIKERT)
            ]
        return

    dimension.scoring_kind = 'likert'
    dimension.scale_label = 'standard'
    for question in dimension.questions:
        if not question.options:
            question.options = [
                ParsedOption(order=index + 1, text=label, value=index + 1)
                for index, label in enumerate(STANDARD_LIKERT)
            ]


def parse_question_bank_text(
    text: str,
    *,
    source_file: str = '',
    version: str = '1.0',
) -> ParsedQuestionBank:
    lines = text.splitlines()
    checksum = hashlib.sha256(text.encode('utf-8')).hexdigest()

    standard_instructions = ''
    for line in lines:
        if line.strip().startswith('STANDARD OPTIONS'):
            standard_instructions = line.strip()
            break

    bank = ParsedQuestionBank(
        version=version,
        source_file=source_file,
        checksum=checksum,
    )

    current_module: Optional[ParsedModule] = None
    current_dimension: Optional[ParsedDimension] = None
    dimension_counter = 0

    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith('IMPLEMENTATION'):
            break

        module_match = MODULE_RE.match(line)
        if module_match:
            order = int(module_match.group(1))
            title = module_match.group(2).strip()
            slug = module_match.group(3).strip()
            current_module = ParsedModule(
                order=order,
                display_code=f'{order:02d}',
                slug=slug,
                title=title,
                standard_instructions=standard_instructions,
            )
            bank.modules.append(current_module)
            current_dimension = None
            dimension_counter = 0
            continue

        if current_module is None:
            continue

        if is_key_line(line):
            current_module.key_map.update(_parse_key_line(line))
            current_module.notes.append(line)
            continue

        if is_note_line(line):
            current_module.notes.append(line)
            continue

        question_match = QUESTION_RE.match(line)
        if question_match:
            if current_dimension is None:
                dimension_counter += 1
                current_dimension = ParsedDimension(
                    name='General',
                    order=dimension_counter,
                )
                current_module.dimensions.append(current_dimension)

            order = int(question_match.group(1))
            body = question_match.group(2).strip()
            body, markers = _strip_marker(body)

            options_raw = None
            if ' | ' in body:
                body, options_raw = body.split(' | ', 1)
                body = body.strip()

            dimension_name_lower = current_dimension.name.lower()
            is_open_ended = 'open-ended' in dimension_name_lower

            question = ParsedQuestion(
                order=order,
                text=body,
                question_type='likert',
                is_reverse_scored='R' in markers,
                is_preference='P' in markers,
                markers=markers,
                source_line=line_number,
            )

            if options_raw is not None:
                option_texts = [
                    part.strip() for part in options_raw.split(' / ') if part.strip()
                ]
                question.question_type = 'mcq'
                question.options = [
                    ParsedOption(order=index + 1, text=option_text)
                    for index, option_text in enumerate(option_texts)
                ]
            elif is_open_ended:
                question.question_type = 'open_ended'
            elif 'preference' in dimension_name_lower or question.is_preference:
                question.question_type = 'preference'
            else:
                question.question_type = 'likert'

            current_dimension.questions.append(question)
            continue

        dimension_counter += 1
        current_dimension = ParsedDimension(
            name=line,
            order=dimension_counter,
        )
        current_module.dimensions.append(current_dimension)

    for module in bank.modules:
        for dimension in module.dimensions:
            _finalize_dimension(dimension, module)
        _audit_objective_key(bank, module)

    bank.issues.extend(
        issue
        for module in bank.modules
        for issue in module.issues
    )
    return bank


SOURCE_REVIEW_EXCLUSIONS: dict[str, dict[int, str]] = {
    'iq': {
        11: 'Source review: ambiguous options; excluded pending revision.',
        16: 'Source review: ambiguous options; excluded pending revision.',
    },
}


def _audit_objective_key(bank: ParsedQuestionBank, module: ParsedModule) -> None:
    exclusions = SOURCE_REVIEW_EXCLUSIONS.get(module.slug, {})

    for dimension in module.dimensions:
        if dimension.scoring_kind != 'objective':
            continue
        for question in dimension.questions:
            if question.order in module.key_map:
                key = module.key_map[question.order]
                option_texts = [option.text for option in question.options]
                index, method = resolve_key_to_option(key, option_texts)

                if index is None:
                    reason = (
                        'Objective answer key is ambiguous against the supplied '
                        'options' if method == 'ambiguous' else
                        'Objective answer key could not be matched to any supplied option'
                    )
                    question.is_active = False
                    question.exclusion_reason = reason
                    module.issues.append({
                        'severity': 'error',
                        'code': 'objective_key_unresolved',
                        'module_slug': module.slug,
                        'question_order': question.order,
                        'message': f'{reason}: key={key!r}',
                        'details': {
                            'key': key,
                            'options': option_texts,
                            'method': method,
                        },
                    })
                else:
                    for option_index, option in enumerate(question.options):
                        option.is_correct = option_index == index

                    if method == 'substring':
                        module.issues.append({
                            'severity': 'warning',
                            'code': 'objective_key_fuzzy_match',
                            'module_slug': module.slug,
                            'question_order': question.order,
                            'message': (
                                'Objective answer key required normalized matching; '
                                'source key preserved in the audit trail.'
                            ),
                            'details': {
                                'key': key,
                                'matched_option': question.options[index].text,
                                'method': method,
                            },
                        })
            elif not any(option.is_correct for option in question.options):
                reason = 'Objective item has no answer key in the source file.'
                question.is_active = False
                question.exclusion_reason = reason
                module.issues.append({
                    'severity': 'error',
                    'code': 'objective_key_missing',
                    'module_slug': module.slug,
                    'question_order': question.order,
                    'message': reason,
                    'details': {
                        'options': [option.text for option in question.options],
                    },
                })

            if question.order in exclusions:
                question.is_active = False
                question.exclusion_reason = exclusions[question.order]
                module.issues.append({
                    'severity': 'warning',
                    'code': 'excluded_pending_revision',
                    'module_slug': module.slug,
                    'question_order': question.order,
                    'message': exclusions[question.order],
                    'details': {
                        'key': module.key_map.get(question.order),
                    },
                })


def parse_question_bank_file(
    path: str | Path,
    *,
    version: str = '1.0',
) -> ParsedQuestionBank:
    path = Path(path)
    text = path.read_text(encoding='utf-8')
    return parse_question_bank_text(
        text,
        source_file=str(path),
        version=version,
    )
