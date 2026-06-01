#!/bin/bash

# PolicyCompass one-command production deploy.
# Services: PostgreSQL + backend + frontend + Caddy.

set -e

COMPOSE_FILE="docker-compose.prod.yml"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo "=========================================="
echo "PolicyCompass deploy"
echo "=========================================="

if ! command -v docker >/dev/null 2>&1; then
    echo -e "${RED}Error: Docker is not installed.${NC}"
    exit 1
fi

if ! command -v docker-compose >/dev/null 2>&1; then
    echo -e "${RED}Error: docker-compose is not installed.${NC}"
    exit 1
fi

echo -e "${YELLOW}Step 1/7: Load environment${NC}"
if [ ! -f .env ]; then
    echo -e "${YELLOW}.env not found. Creating one for local PostgreSQL container.${NC}"

    read -p "PostgreSQL password (leave empty to generate): " POSTGRES_PASSWORD
    read -p "JWT Secret Key (leave empty to generate): " SECRET_KEY
    read -p "LLM API Key: " QWEN_API_KEY
    read -p "LLM Base URL [https://dashscope.aliyuncs.com/compatible-mode/v1]: " QWEN_BASE_URL
    read -p "LLM Model [qwen-plus]: " QWEN_MODEL
    read -p "Domain or server IP [localhost]: " DOMAIN

    if [ -z "$POSTGRES_PASSWORD" ]; then
        POSTGRES_PASSWORD=$(openssl rand -hex 16)
        echo -e "${GREEN}Generated POSTGRES_PASSWORD.${NC}"
    fi

    if [ -z "$SECRET_KEY" ]; then
        SECRET_KEY=$(openssl rand -hex 32)
        echo -e "${GREEN}Generated SECRET_KEY.${NC}"
    fi

    QWEN_BASE_URL=${QWEN_BASE_URL:-https://dashscope.aliyuncs.com/compatible-mode/v1}
    QWEN_MODEL=${QWEN_MODEL:-qwen-plus}
    DOMAIN=${DOMAIN:-localhost}

    cat > .env << EOF
# PostgreSQL in docker-compose.prod.yml
POSTGRES_DB=policy
POSTGRES_USER=policy
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
DATABASE_URL=postgresql+asyncpg://policy:${POSTGRES_PASSWORD}@postgres:5432/policy

# JWT
SECRET_KEY=${SECRET_KEY}
ACCESS_TOKEN_EXPIRE_MINUTES=60

# LLM provider compatible with OpenAI SDK
QWEN_API_KEY=${QWEN_API_KEY}
QWEN_BASE_URL=${QWEN_BASE_URL}
QWEN_MODEL=${QWEN_MODEL}

# File uploads
UPLOAD_DIR=./uploads

# Domain
DOMAIN=${DOMAIN}
EOF
    echo -e "${GREEN}.env created.${NC}"
else
    echo -e "${GREEN}.env exists. Using current configuration.${NC}"
fi

if grep -q "@localhost:" .env; then
    echo -e "${RED}Error: .env DATABASE_URL still points to localhost.${NC}"
    echo "For Docker production deploy, use:"
    echo "DATABASE_URL=postgresql+asyncpg://policy:<password>@postgres:5432/policy"
    echo "And set matching POSTGRES_PASSWORD=<password>."
    exit 1
fi

set -a
. ./.env
set +a

POSTGRES_DB=${POSTGRES_DB:-policy}
POSTGRES_USER=${POSTGRES_USER:-policy}

echo -e "${YELLOW}Step 2/7: Stop old app containers, keep volumes${NC}"
docker-compose -f "$COMPOSE_FILE" down 2>/dev/null || true

echo -e "${YELLOW}Step 3/7: Build images${NC}"
docker-compose -f "$COMPOSE_FILE" build --no-cache

echo -e "${YELLOW}Step 4/7: Start PostgreSQL${NC}"
docker-compose -f "$COMPOSE_FILE" up -d postgres

echo -e "${YELLOW}Waiting for PostgreSQL...${NC}"
for i in $(seq 1 30); do
    if docker-compose -f "$COMPOSE_FILE" exec -T postgres pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1; then
        echo -e "${GREEN}PostgreSQL is ready.${NC}"
        break
    fi
    if [ "$i" -eq 30 ]; then
        echo -e "${RED}PostgreSQL did not become ready in time.${NC}"
        docker-compose -f "$COMPOSE_FILE" logs postgres
        exit 1
    fi
    sleep 2
done

echo -e "${YELLOW}Step 5/7: Run database migrations${NC}"
docker-compose -f "$COMPOSE_FILE" run --rm backend alembic upgrade head

echo -e "${YELLOW}Step 6/7: Start application services${NC}"
docker-compose -f "$COMPOSE_FILE" up -d

echo -e "${YELLOW}Step 7/7: Health checks${NC}"
sleep 10
docker-compose -f "$COMPOSE_FILE" ps

if curl -f http://localhost:8001/health >/dev/null 2>&1; then
    echo -e "${GREEN}Backend health check passed.${NC}"
else
    echo -e "${RED}Backend health check failed.${NC}"
fi

if curl -f http://localhost:3002 >/dev/null 2>&1; then
    echo -e "${GREEN}Frontend health check passed.${NC}"
else
    echo -e "${RED}Frontend health check failed.${NC}"
fi

if curl -f http://localhost:8090 >/dev/null 2>&1; then
    echo -e "${GREEN}Caddy proxy health check passed.${NC}"
else
    echo -e "${RED}Caddy proxy health check failed.${NC}"
fi

echo ""
echo "=========================================="
echo -e "${GREEN}Deploy finished.${NC}"
echo "=========================================="
echo "Public entry: http://${DOMAIN:-SERVER_IP}:8090"
echo "Local Caddy:  http://localhost:8090"
echo "Backend API:  http://localhost:8001"
echo ""
echo "Common commands:"
echo "  docker-compose -f $COMPOSE_FILE ps"
echo "  docker-compose -f $COMPOSE_FILE logs -f"
echo "  docker-compose -f $COMPOSE_FILE restart"
echo "  docker-compose -f $COMPOSE_FILE down"
echo ""
echo "Note: docker-compose down does not delete PostgreSQL data."
echo "Do not run docker-compose down -v unless you intentionally want to delete database volumes."
