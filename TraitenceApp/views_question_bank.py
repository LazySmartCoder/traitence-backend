import json
from pathlib import Path

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

MODULE_META = {
    "IQ": {"duration_minutes": 30, "title": "Intelligence & Cognitive Ability"},
}


@api_view(["GET"])
@permission_classes([AllowAny])
def module_questions(request, module_name: str):
    bank_dir = Path(settings.BASE_DIR) / "Question_Banks"
    key = module_name.strip().upper()
    file_path = bank_dir / f"{key}.json"
    if not file_path.exists():
        match = next((p for p in bank_dir.glob("*.json") if p.stem.upper() == key), None)
        if not match:
            return Response({"detail": "Module not found."}, status=status.HTTP_404_NOT_FOUND)
        file_path = match

    questions = json.loads(file_path.read_text(encoding="utf-8"))
    meta = MODULE_META.get(file_path.stem.upper(), {"duration_minutes": None, "title": file_path.stem})
    return Response(
        {
            "module": file_path.stem.upper(),
            "title": meta["title"],
            "duration_minutes": meta["duration_minutes"],
            "total_questions": len(questions),
            "questions": questions,
        }
    )
