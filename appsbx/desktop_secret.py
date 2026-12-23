"""Host-only libsecret adapter, invoked with the system Python in isolated mode."""

import sys


def main():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret

    operation, instance = sys.argv[1:]
    schema = Secret.Schema.new("org.appsbx.LauncherKeyring", Secret.SchemaFlags.NONE,
                               {"instance": Secret.SchemaAttributeType.STRING})
    attrs = {"instance": instance}
    if operation == "lookup":
        value = Secret.password_lookup_sync(schema, attrs, None)
        if value is not None:
            sys.stdout.buffer.write(value.encode("utf-8"))
    elif operation == "store":
        value = sys.stdin.buffer.read().decode("utf-8")
        if not value or not Secret.password_store_sync(
                schema, attrs, Secret.COLLECTION_DEFAULT,
                f"AppSBX launcher keyring ({instance[:12]})", value, None):
            raise RuntimeError("storage failed")
    elif operation == "clear":
        Secret.password_clear_sync(schema, attrs, None)
    else:
        raise ValueError("unknown operation")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Never echo a libsecret error containing secret material.
        sys.exit(1)
