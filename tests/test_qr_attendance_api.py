"""Focused tests for QR attendance geometry and QR-session API integration."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Isolate API tests from a developer's real attendance database.
os.environ['FRS_DATA_HOME'] = tempfile.mkdtemp(prefix='frs-qr-api-test-')
os.environ.setdefault('FRS_ADMIN_USERNAME', 'admin')
os.environ.setdefault('FRS_ADMIN_PASSWORD', 'ChangeMe123!')
os.environ.setdefault('FRS_JWT_SECRET', 'test-only-jwt-secret-value-123456789012')
os.environ.setdefault('FRS_QR_SECRET', 'test-only-qr-secret-value-123456789012')

from backend.app import app, haversine_m  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def test_haversine_zero_distance():
    assert haversine_m(14.6819, 77.6006, 14.6819, 77.6006) == 0


def test_haversine_known_short_distance():
    # Roughly 111 metres north at this latitude.
    distance = haversine_m(0, 0, 0.001, 0)
    assert 110 < distance < 112


def test_admin_can_create_and_list_qr_session():
    client = TestClient(app)
    username = os.getenv('FRS_ADMIN_USERNAME', 'admin')
    password = os.getenv('FRS_ADMIN_PASSWORD', 'ChangeMe123!')
    login = client.post('/api/auth/login', json={'username': username, 'password': password})
    assert login.status_code == 200, login.text
    headers = {'Authorization': 'Bearer ' + login.json()['access_token']}
    created = client.post('/api/admin/qr-sessions', headers=headers, json={
        'label': 'Automated test session', 'duration_minutes': 5,
        'latitude': 14.6819, 'longitude': 77.6006, 'radius_m': 100,
    })
    assert created.status_code == 201, created.text
    payload = created.json()
    assert payload['session_id']
    assert payload['qr_token']
    assert payload['qr_png_base64']
    assert payload['expires_at']
    listed = client.get('/api/admin/qr-sessions', headers=headers)
    assert listed.status_code == 200
    assert any(row['id'] == payload['session_id'] for row in listed.json())


def test_student_cannot_create_qr_session():
    client = TestClient(app)
    response = client.post('/api/admin/qr-sessions', json={
        'label': 'Not allowed', 'duration_minutes': 5,
        'latitude': 0, 'longitude': 0, 'radius_m': 100,
    })
    assert response.status_code == 401
