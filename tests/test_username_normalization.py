from src.components.auth.auth_models import LoginRequest
from src.components.league.league_models import AddLeagueMemberRequest
from src.components.user.user_models import AddRoleDto, CreateUserDto, UpdateUserRequest


def test_login_username_is_lowercased_and_trimmed():
    assert LoginRequest(username="  John.Doe ", password="x").username == "john.doe"


def test_update_username_is_lowercased():
    assert UpdateUserRequest(username="Jane.DOE").username == "jane.doe"


def test_update_without_username_stays_none():
    assert UpdateUserRequest(first_name="Jane").username is None


def test_add_role_username_is_lowercased():
    assert AddRoleDto(username="Admin.User", role="admin").username == "admin.user"


def test_add_league_member_username_is_lowercased():
    assert AddLeagueMemberRequest(username="Pat.Smith").username == "pat.smith"


def test_created_username_is_lowercase():
    dto = CreateUserDto(first_name="JOHN", last_name="McDoe", email="j@example.com")
    assert dto.username == dto.username.lower()


# --- Route params: usernames in URLs and query strings are lowercased too ---

from fastapi.testclient import TestClient  # noqa: E402

from src.app import app  # noqa: E402
from src.components.league.league_permission import LeaguePermission  # noqa: E402
from src.components.results.results_service import ResultsService  # noqa: E402
from src.components.user.user_service import UserService  # noqa: E402
from src.security.permission_checker import PermissionChecker  # noqa: E402


class _Token:
    sub = "neil.jakhete"
    is_admin = False


class _FakeResults:
    asked_for = None

    async def get_user_season_results(self, year, league_id, username):
        self.asked_for = username
        return {"username": username, "picks": [], "rank": None, "totalScore": 0}


class _FakeUsers:
    asked_for = None

    def get_user(self, username):
        self.asked_for = username
        return {"id": 1, "username": username, "email": "n@example.com"}


def test_query_username_is_lowercased():
    fake = _FakeResults()
    app.dependency_overrides[ResultsService.create] = lambda: fake
    app.dependency_overrides[LeaguePermission.league_member] = lambda: _Token()
    try:
        response = TestClient(app).get(
            "/results/1/2026/user-picks?username=Neil.JAKHETE"
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert fake.asked_for == "neil.jakhete"


def test_path_username_is_lowercased():
    fake = _FakeUsers()
    app.dependency_overrides[UserService.create] = lambda: fake
    app.dependency_overrides[PermissionChecker.authenticated] = lambda: _Token()
    try:
        response = TestClient(app).get("/user/Neil.JAKHETE")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert fake.asked_for == "neil.jakhete"


def test_owner_check_ignores_case():
    # Neil editing "/user/Neil.Jakhete" is still Neil editing his own profile.
    UserService._validate_current_user(None, username="Neil.Jakhete", token=_Token())
