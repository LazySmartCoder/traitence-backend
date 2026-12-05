from django.urls import path

from .views_question_bank import module_questions

urlpatterns = [
    path("<str:module_name>", module_questions, name="module-questions"),
]
