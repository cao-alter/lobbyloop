HEADERS = {"X-Requested-With": "signage"}
ADMIN_PASSWORD = "dashboard-test-password"
TV_HEADERS = {"X-TV-Token": "player-test-token"}


def login(client) -> None:
    response = client.post("/api/login", json={"password": ADMIN_PASSWORD}, headers=HEADERS)
    assert response.status_code == 200, response.text
