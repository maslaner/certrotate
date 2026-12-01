PY = PYTHONPATH=$(CURDIR)/.deps:$(CURDIR)/backend python3
RUFF ?= ruff

.PHONY: deps test lint run demo docker-build helm-lint ui-test

deps:
	pip install --break-system-packages --target .deps -r backend/requirements-dev.txt

test:
	cd backend && $(PY) -m pytest -q

lint:
	$(RUFF) check backend

run:
	cd backend && FRONTEND_DIR=$(CURDIR)/frontend $(PY) -m uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8080

demo:
	$(PY) backend/demo/server.py --port 8099

ui-test:
	$(PY) -m pytest -q tests/ui

docker-build:
	docker build -t certrotate:dev .

helm-lint:
	helm lint charts/certrotate && helm lint charts/certrotate -f charts/certrotate/ci/full-values.yaml && helm lint charts/certrotate -f charts/certrotate/ci/postgres-values.yaml && helm lint charts/certrotate -f charts/certrotate/ci/hardening-values.yaml && helm lint charts/certrotate -f charts/certrotate/ci/sqlite-backup-values.yaml && helm lint charts/certrotate -f charts/certrotate/ci/external-readonly-values.yaml

.PHONY: security
security: ## static analysis (bandit) and image scan (trivy via docker)
	python3 -m bandit -q -r backend/app -x backend/app/assets -ll
	docker build -q -t certrotate:scan .
	docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:latest image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 certrotate:scan

.PHONY: bundle-validate
bundle-validate:
	docker run --rm -v $(CURDIR)/bundle:/b quay.io/operator-framework/operator-sdk:latest bundle validate /b
