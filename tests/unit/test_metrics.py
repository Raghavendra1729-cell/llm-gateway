from app.services.metrics import Metrics


def test_build_info_shows_one_version_with_value_one():
    metrics = Metrics()
    metrics.set_build_info("abc1234")
    assert 'gateway_build_info{version="abc1234"} 1.0' in metrics.render().decode()


def test_build_info_setting_twice_keeps_one_series():
    metrics = Metrics()
    metrics.set_build_info("abc1234")
    metrics.set_build_info("abc1234")
    metrics.set_build_info("def5678")
    lines = [
        line
        for line in metrics.render().decode().splitlines()
        if line.startswith("gateway_build_info{")
    ]
    assert lines == ['gateway_build_info{version="def5678"} 1.0']
