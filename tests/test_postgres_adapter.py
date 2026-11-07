import inspect

from domain.postgres_persistence import PostgresApplicationRepository
from domain.repository import ApplicationRepository


def test_postgres_adapter_can_be_configured_without_connecting():
    repository = PostgresApplicationRepository(
        "postgresql://user:password@localhost:5432/applications",
        migrate=False,
    )
    assert repository.database_url.startswith("postgresql://")
    assert isinstance(repository, ApplicationRepository)


def test_postgres_adapter_exposes_repository_interface():
    expected_methods = {
        "create_user",
        "authenticate_user",
        "get_user_by_username",
        "save_application",
        "get_application",
        "get_application_access",
        "list_application_summaries",
        "record_event",
        "list_events",
        "save_review",
        "list_reviews",
    }
    assert expected_methods <= set(dir(PostgresApplicationRepository))
    assert any(
        name == "migrate"
        for name, _ in inspect.getmembers(PostgresApplicationRepository, predicate=inspect.isfunction)
    )
