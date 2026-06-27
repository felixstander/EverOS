#!/bin/sh
set -eu

SOURCE_DIR="${SOURCE_DIR:-/Users/felixcxr/code/EverOS}"
TARGET_DIR="${TARGET_DIR:-/Users/felixcxr/Desktop/everos_shenbin}"
DOCKERFILE_SOURCE="${DOCKERFILE_SOURCE:-/Users/felixcxr/Desktop/EverOS_shenbin/Dockerfile}"

mkdir -p \
  "$TARGET_DIR/src/everos/component" \
  "$TARGET_DIR/src/everos/component/config" \
  "$TARGET_DIR/src/everos/component/llm" \
  "$TARGET_DIR/src/everos/component/embedding" \
  "$TARGET_DIR/src/everos/config" \
  "$TARGET_DIR/src/everos/templates" \
  "$TARGET_DIR/src/everos/entrypoints/api/routes" \
  "$TARGET_DIR/src/everos/memory/search" \
  "$TARGET_DIR/src/everos/service" \
  "$TARGET_DIR/tests/unit/test_component/test_llm" \
  "$TARGET_DIR/tests/unit/test_component/test_embedding"

cp "$SOURCE_DIR/src/everos/component/bigmodel_auth.py" "$TARGET_DIR/src/everos/component/bigmodel_auth.py"
cp "$SOURCE_DIR/src/everos/component/kunpeng_auth.py" "$TARGET_DIR/src/everos/component/kunpeng_auth.py"
cp "$SOURCE_DIR/src/everos/component/request_context.py" "$TARGET_DIR/src/everos/component/request_context.py"
cp "$SOURCE_DIR/src/everos/component/config/config_prd.conf" "$TARGET_DIR/src/everos/component/config/config_prd.conf"
cp "$SOURCE_DIR/src/everos/component/config/config_stg.conf" "$TARGET_DIR/src/everos/component/config/config_stg.conf"
cp "$SOURCE_DIR/src/everos/component/config/service_config.py" "$TARGET_DIR/src/everos/component/config/service_config.py"

cp "$SOURCE_DIR/src/everos/component/llm/__init__.py" "$TARGET_DIR/src/everos/component/llm/__init__.py"
cp "$SOURCE_DIR/src/everos/component/llm/bigmodel_provider.py" "$TARGET_DIR/src/everos/component/llm/bigmodel_provider.py"
cp "$SOURCE_DIR/src/everos/component/llm/company_provider.py" "$TARGET_DIR/src/everos/component/llm/company_provider.py"
cp "$SOURCE_DIR/src/everos/component/llm/factory.py" "$TARGET_DIR/src/everos/component/llm/factory.py"
cp "$SOURCE_DIR/src/everos/component/llm/kunpeng_provider.py" "$TARGET_DIR/src/everos/component/llm/kunpeng_provider.py"
cp "$SOURCE_DIR/src/everos/component/llm/validate_bigmodel_provider.py" "$TARGET_DIR/src/everos/component/llm/validate_bigmodel_provider.py"

cp "$SOURCE_DIR/src/everos/component/embedding/__init__.py" "$TARGET_DIR/src/everos/component/embedding/__init__.py"
cp "$SOURCE_DIR/src/everos/component/embedding/bigmodel_provider.py" "$TARGET_DIR/src/everos/component/embedding/bigmodel_provider.py"
cp "$SOURCE_DIR/src/everos/component/embedding/factory.py" "$TARGET_DIR/src/everos/component/embedding/factory.py"
cp "$SOURCE_DIR/src/everos/component/embedding/kunpeng_provider.py" "$TARGET_DIR/src/everos/component/embedding/kunpeng_provider.py"
cp "$SOURCE_DIR/src/everos/component/embedding/validate_bigmodel_provider.py" "$TARGET_DIR/src/everos/component/embedding/validate_bigmodel_provider.py"

cp "$SOURCE_DIR/src/everos/config/settings.py" "$TARGET_DIR/src/everos/config/settings.py"
cp "$SOURCE_DIR/src/everos/templates/env.template" "$TARGET_DIR/src/everos/templates/env.template"
cp "$SOURCE_DIR/src/everos/entrypoints/api/routes/memorize.py" "$TARGET_DIR/src/everos/entrypoints/api/routes/memorize.py"
cp "$SOURCE_DIR/src/everos/entrypoints/api/routes/search.py" "$TARGET_DIR/src/everos/entrypoints/api/routes/search.py"
cp "$SOURCE_DIR/src/everos/memory/search/manager.py" "$TARGET_DIR/src/everos/memory/search/manager.py"
cp "$SOURCE_DIR/src/everos/service/search.py" "$TARGET_DIR/src/everos/service/search.py"

cp "$SOURCE_DIR/tests/unit/test_component/test_llm/test_factory.py" "$TARGET_DIR/tests/unit/test_component/test_llm/test_factory.py"
cp "$SOURCE_DIR/tests/unit/test_component/test_llm/test_kunpeng_provider.py" "$TARGET_DIR/tests/unit/test_component/test_llm/test_kunpeng_provider.py"
cp "$SOURCE_DIR/tests/unit/test_component/test_embedding/test_factory.py" "$TARGET_DIR/tests/unit/test_component/test_embedding/test_factory.py"
cp "$SOURCE_DIR/tests/unit/test_component/test_embedding/test_kunpeng_provider.py" "$TARGET_DIR/tests/unit/test_component/test_embedding/test_kunpeng_provider.py"

if [ -f "$DOCKERFILE_SOURCE" ]; then
  cp "$DOCKERFILE_SOURCE" "$TARGET_DIR/Dockerfile"
fi

echo "已同步 BigModel LLM、Embedding、request_id、配置模板、测试和 Dockerfile 到 $TARGET_DIR"
