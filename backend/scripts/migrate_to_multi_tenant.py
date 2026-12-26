#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Migration script to convert existing single-tenant data to multi-tenant structure.

This script:
1. Creates the 'default' tenant if not exists
2. Moves existing workspace data under tenants/default/
3. Updates config.json with tenant configuration
4. Creates tenant-aware auth.json structure
"""

import json
import os
import shutil
import sys
from pathlib import Path
from datetime import datetime

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

try:
    from yanzhiti.constant import WORKING_DIR, SECRET_DIR
    from yanzhiti.tenancy.models import Tenant, TenantTier, TenantQuota
    from yanzhiti.config.utils import get_config_path
except ImportError as e:
    print(f"ERROR: 无法导入 yanzhiti 模块: {e}")
    print("请确保 yanzhiti 包已安装或 src/ 目录存在")
    sys.exit(1)


def migrate_workspace_data():
    """Move existing workspace data to tenant-isolated structure."""
    print("Migrating workspace data...")

    # Create tenant directory structure
    tenant_dir = WORKING_DIR / "tenants" / "default"
    tenant_workspaces = tenant_dir / "workspaces"
    tenant_memory = tenant_dir / "memory"
    tenant_skills = tenant_dir / "skills"
    tenant_data = tenant_dir / "data"

    for d in [tenant_workspaces, tenant_memory, tenant_skills, tenant_data]:
        d.mkdir(parents=True, exist_ok=True)

    # Move existing workspaces
    old_workspaces = WORKING_DIR / "workspaces"
    if old_workspaces.exists() and old_workspaces.is_dir():
        for item in old_workspaces.iterdir():
            if item.is_dir():
                dest = tenant_workspaces / item.name
                if not dest.exists():
                    print(f"  Moving {item} -> {dest}")
                    shutil.move(str(item), str(dest))

    # Move existing memory
    old_memory = WORKING_DIR / "memory"
    if old_memory.exists() and old_memory.is_dir():
        for item in old_memory.iterdir():
            dest = tenant_memory / item.name
            if not dest.exists():
                print(f"  Moving {item} -> {dest}")
                shutil.move(str(item), str(dest))

    # Move skills
    old_skills = WORKING_DIR / "skills"
    if old_skills.exists() and old_skills.is_dir():
        for item in old_skills.iterdir():
            dest = tenant_skills / item.name
            if not dest.exists():
                print(f"  Moving {item} -> {dest}")
                shutil.move(str(item), str(dest))

    print("Workspace data migration complete")


def migrate_config():
    """Update config.json with tenant configuration."""
    print("Migrating config.json...")

    config_path = get_config_path()
    if not config_path.exists():
        print("  No config.json found, skipping")
        return

    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    # Add tenant configuration
    if "tenants" not in config:
        config["tenants"] = {
            "default": {
                "id": "default",
                "name": "Default",
                "slug": "default",
                "tier": "free",
                "owner_id": None,
                "quota": {
                    "max_agents": 3,
                    "max_concurrent": 5,
                    "max_qpm": 60,
                    "max_token_quota": 1000000,
                    "max_storage_gb": 10.0,
                    "max_workspace_size_mb": 500,
                },
                "features": {},
                "is_active": True,
            }
        }
        print("  Added default tenant to config")

    # Update agent profiles with tenant_id
    if "agents" in config and "profiles" in config["agents"]:
        for agent_id, profile in config["agents"]["profiles"].items():
            if "tenant_id" not in profile:
                profile["tenant_id"] = "default"
                print(f"  Added tenant_id to agent '{agent_id}'")

    # Add tenant_order if not exists
    if "agents" in config and "tenant_order" not in config["agents"]:
        config["agents"]["tenant_order"] = ["default"]

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)

    print("Config migration complete")


def migrate_auth():
    """Migrate auth.json to multi-tenant structure."""
    print("Migrating auth.json...")

    auth_file = SECRET_DIR / "auth.json"
    if not auth_file.exists():
        print("  No auth.json found, skipping")
        return

    with open(auth_file, "r", encoding="utf-8") as f:
        auth_data = json.load(f)

    # Check if already migrated
    if "tenants" in auth_data:
        print("  Already migrated, skipping")
        return

    # Migrate single user to default tenant
    if "user" in auth_data:
        user = auth_data["user"]
        username = user.get("username", "admin")

        auth_data["tenants"] = {
            "default": {
                "users": {
                    username: {
                        "user_id": username,
                        "username": username,
                        "password_hash": user.get("password_hash", ""),
                        "password_salt": user.get("password_salt", ""),
                        "role": "admin",
                        "created_at": user.get("created_at", datetime.utcnow().timestamp()),
                        "is_active": True,
                    }
                },
                "created_at": datetime.utcnow().timestamp(),
            }
        }

        # Keep legacy user for backward compatibility
        # (will be removed after verification)

        with open(auth_file, "w", encoding="utf-8") as f:
            json.dump(auth_data, f, indent=2, ensure_ascii=False)

        print(f"  Migrated user '{username}' to default tenant")

    print("Auth migration complete")


def main():
    print("=" * 60)
    print("YanZhiTi Multi-Tenant Migration")
    print("=" * 60)

    # Confirm
    if len(sys.argv) > 1 and sys.argv[1] == "--force":
        pass
    else:
        confirm = input("This will modify your data. Continue? (y/N): ")
        if confirm.lower() != "y":
            print("Aborted")
            return

    try:
        migrate_workspace_data()
        migrate_config()
        migrate_auth()

        print("=" * 60)
        print("Migration completed successfully!")
        print("=" * 60)
        print("\nNext steps:")
        print("1. Restart YanZhiTi to apply changes")
        print("2. Verify all agents work correctly")
        print("3. Create new tenants via /api/v1/tenancy/tenants")

    except Exception as e:
        print(f"\nError during migration: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()