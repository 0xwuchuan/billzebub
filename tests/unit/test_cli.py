from pathlib import Path
from uuid import UUID, uuid4

import pytest

from billzebub.apple_wallet import ReplayReport
from billzebub.config import Settings
from billzebub.entrypoints import cli
from billzebub.financial_accounts import (
    FinancialAccountBootstrapCommand,
    FinancialAccountBootstrapPlan,
)
from billzebub.imports import FailedImportPurgeReport
from billzebub.jev_categorizer import JevRequeueReport
from billzebub.merchant_memory import MemoryBackfillReport
from billzebub.persistence.models import FinancialAccountKind
from billzebub.statement_reextract import (
    StatementReextractAction,
    StatementReextractReport,
)
from billzebub.uob_ref_no_backfill import UobRefNoBackfillReport


class FakeDatabase:
    def __init__(self, _settings: Settings) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeAliases:
    account_slug: str | None = None
    card_label: str | None = None

    def __init__(self, _database: FakeDatabase) -> None:
        pass

    def add_apple_wallet_card(self, *, account_slug: str, card_label: str) -> None:
        type(self).account_slug = account_slug
        type(self).card_label = card_label


class FakeBootstrap:
    command: FinancialAccountBootstrapCommand | None = None
    dry_run: bool | None = None

    def __init__(self, _database: FakeDatabase, *, inbox_root: Path, password_root: Path) -> None:
        self.inbox_root = inbox_root
        self.password_root = password_root

    def bootstrap(
        self,
        command: FinancialAccountBootstrapCommand,
        *,
        dry_run: bool = False,
    ) -> FinancialAccountBootstrapPlan:
        type(self).command = command
        type(self).dry_run = dry_run
        return FinancialAccountBootstrapPlan(
            slug=command.slug,
            institution=command.institution,
            kind=command.kind,
            default_currency=command.default_currency,
            statement_adapter_key=command.statement_adapter_key,
            password_configured=False,
        )


def test_account_bootstrap_cli_reads_private_identifier_and_prints_no_sensitive_value(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    identifier_file = tmp_path / "private-identifier"
    identifier_file.write_text("synthetic-private-account-identifier\n", encoding="utf-8")
    identifier_file.chmod(0o600)
    settings = Settings(
        artifact_root=tmp_path / "artifacts",
        statement_inbox_root=tmp_path / "inbox",
        statement_password_root=tmp_path / "passwords",
    )
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "FinancialAccountBootstrap", FakeBootstrap)

    cli.main(
        [
            "account",
            "bootstrap",
            "--slug",
            "synthetic-primary-card",
            "--display-name",
            "Synthetic Primary Card",
            "--institution",
            "synthetic",
            "--currency",
            "SGD",
            "--statement-adapter",
            "synthetic-card",
            "--statement-account-identifier-file",
            str(identifier_file),
            "--dry-run",
        ]
    )

    output = capsys.readouterr().out
    assert FakeBootstrap.dry_run is True
    assert FakeBootstrap.command is not None
    assert FakeBootstrap.command.kind is FinancialAccountKind.CREDIT_CARD
    assert (
        FakeBootstrap.command.statement_account_identifier == "synthetic-private-account-identifier"
    )
    assert (
        output == "Financial Account dry run passed; no database or filesystem changes were made.\n"
    )
    assert "synthetic-private-account-identifier" not in output
    assert identifier_file.name not in output


def test_apple_wallet_alias_cli_reads_private_label_and_never_prints_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    label_file = tmp_path / "private-card-label"
    label_file.write_text("Synthetic Wallet Card Label\n", encoding="utf-8")
    label_file.chmod(0o600)
    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "FinancialAccountAliases", FakeAliases)

    cli.main(
        [
            "account",
            "apple-wallet-alias",
            "--slug",
            "synthetic-primary-card",
            "--card-label-file",
            str(label_file),
        ]
    )

    output = capsys.readouterr().out
    assert FakeAliases.account_slug == "synthetic-primary-card"
    assert FakeAliases.card_label == "Synthetic Wallet Card Label"
    assert output == "Apple Wallet card alias configured.\n"
    assert "Synthetic Wallet Card Label" not in output
    assert label_file.name not in output


def test_account_bootstrap_cli_rejects_broadly_readable_identifier_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    identifier_file = tmp_path / "private-identifier"
    identifier_file.write_text("synthetic-private-account-identifier", encoding="utf-8")
    identifier_file.chmod(0o644)
    settings = Settings(
        artifact_root=tmp_path / "artifacts",
        statement_inbox_root=tmp_path / "inbox",
        statement_password_root=tmp_path / "passwords",
    )
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    monkeypatch.setattr(cli, "Database", FakeDatabase)

    with pytest.raises(SystemExit, match="setup failed"):
        cli.main(
            [
                "account",
                "bootstrap",
                "--slug",
                "synthetic-primary-card",
                "--display-name",
                "Synthetic Primary Card",
                "--institution",
                "synthetic",
                "--currency",
                "SGD",
                "--statement-adapter",
                "synthetic-card",
                "--statement-account-identifier-file",
                str(identifier_file),
            ]
        )


class FakeAppleWalletIngestion:
    extraction_ids: tuple[UUID, ...] | None = None
    artifact_ids: tuple[UUID, ...] | None = None

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        pass

    def reprocess(
        self,
        *,
        extraction_ids: tuple[UUID, ...] = (),
        artifact_ids: tuple[UUID, ...] = (),
    ) -> int:
        type(self).extraction_ids = extraction_ids
        type(self).artifact_ids = artifact_ids
        return len(extraction_ids)


def test_apple_wallet_reprocess_cli_forwards_ids_and_prints_no_payload(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    extraction_id = uuid4()
    monkeypatch.setattr(
        cli,
        "Settings",
        lambda: Settings(
            artifact_root=tmp_path / "artifacts",
            apple_wallet_timezone="Asia/Singapore",
        ),
    )
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "AppleWalletIngestion", FakeAppleWalletIngestion)

    cli.main(["apple-wallet", "reprocess", "--extraction-id", str(extraction_id)])

    output = capsys.readouterr().out
    assert FakeAppleWalletIngestion.extraction_ids == (extraction_id,)
    assert FakeAppleWalletIngestion.artifact_ids == ()
    assert output == "Apple Wallet reprocess completed for 1 Source Artifact(s).\n"
    assert "apple-pay" not in output
    assert "$" not in output


def test_apple_wallet_replay_failed_cli_requires_an_explicit_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        cli,
        "Settings",
        lambda: Settings(
            artifact_root=tmp_path / "artifacts",
            apple_wallet_timezone="Asia/Singapore",
        ),
    )
    monkeypatch.setattr(cli, "Database", FakeDatabase)

    with pytest.raises(SystemExit):
        cli.main(["apple-wallet", "replay-failed"])
    with pytest.raises(SystemExit):
        cli.main(["apple-wallet", "replay-failed", "--dry-run", "--apply"])


class FakeReplayIngestion:
    apply: bool | None = None

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        pass

    def replay_failed(self, *, apply: bool = False) -> ReplayReport:
        type(self).apply = apply
        return ReplayReport(
            examined=5,
            would_create=2,
            would_match=1,
            duplicate=1,
            would_ignore={"zero_amount": 1},
            still_rejected={"invalid_amount": 1},
            applied=apply,
            created=2 if apply else 0,
            ignored=1 if apply else 0,
        )


@pytest.mark.parametrize("flag", ["--dry-run", "--apply"])
def test_apple_wallet_replay_failed_cli_prints_counts_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    flag: str,
) -> None:
    monkeypatch.setattr(
        cli,
        "Settings",
        lambda: Settings(
            artifact_root=tmp_path / "artifacts",
            apple_wallet_timezone="Asia/Singapore",
        ),
    )
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "AppleWalletIngestion", FakeReplayIngestion)

    cli.main(["apple-wallet", "replay-failed", flag])

    lines = capsys.readouterr().out.splitlines()
    assert FakeReplayIngestion.apply is (flag == "--apply")
    assert lines[0] == f"mode={'apply' if flag == '--apply' else 'dry-run'}"
    assert lines[1:6] == [
        "examined=5",
        "would_create=2",
        "would_match=1",
        "duplicate=1",
        "would_ignore.blank_test_run=0",
    ]
    assert "would_ignore.zero_amount=1" in lines
    assert "still_rejected.invalid_amount=1" in lines
    assert ("created=2" in lines) is (flag == "--apply")


def test_apple_wallet_replay_failed_cli_prints_every_known_key_including_zeros(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli,
        "Settings",
        lambda: Settings(
            artifact_root=tmp_path / "artifacts",
            apple_wallet_timezone="Asia/Singapore",
        ),
    )
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "AppleWalletIngestion", FakeReplayIngestion)

    cli.main(["apple-wallet", "replay-failed", "--dry-run"])

    lines = capsys.readouterr().out.splitlines()
    ignored = [line for line in lines if line.startswith("would_ignore.")]
    rejected = [line for line in lines if line.startswith("still_rejected.")]
    assert ignored == sorted(ignored)
    assert rejected == sorted(rejected)
    assert "would_ignore.zero_amount=1" in ignored
    assert "would_ignore.probe=0" in ignored
    assert "still_rejected.invalid_amount=1" in rejected
    assert "still_rejected.unmapped_card=0" in rejected
    assert len(ignored) == 7
    assert len(rejected) == 12


class FakeImportCatalog:
    dismissed_failed = 0
    dismissed_id: UUID | None = None
    purge_dry_run: bool | None = None
    purge_all_failed: bool | None = None

    def __init__(self, _database: FakeDatabase) -> None:
        pass

    def dismiss(self, extraction_id: UUID) -> object:
        type(self).dismissed_id = extraction_id
        return type("Record", (), {"id": extraction_id})()

    def dismiss_failed(self) -> int:
        type(self).dismissed_failed += 1
        return 3

    def purge_failed(
        self, *, dry_run: bool = True, all_failed: bool = False
    ) -> FailedImportPurgeReport:
        type(self).purge_dry_run = dry_run
        type(self).purge_all_failed = all_failed
        return FailedImportPurgeReport(
            extraction_ids=(uuid4(),),
            artifact_ids=(uuid4(),),
            skipped_extraction_ids=(),
            dry_run=dry_run,
        )


def test_imports_dismiss_failed_cli_prints_count_without_payloads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    FakeImportCatalog.dismissed_failed = 0
    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "ImportCatalog", FakeImportCatalog)

    cli.main(["imports", "dismiss", "--failed"])

    output = capsys.readouterr().out
    assert FakeImportCatalog.dismissed_failed == 1
    assert output == "Dismissed 3 failed Extraction(s).\n"
    assert "invalid_payload" not in output


def test_imports_purge_failed_defaults_to_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "ImportCatalog", FakeImportCatalog)

    cli.main(["imports", "purge-failed"])

    output = capsys.readouterr().out
    assert FakeImportCatalog.purge_dry_run is True
    assert FakeImportCatalog.purge_all_failed is False
    assert "Would delete 1 failed Extraction(s) and 1 orphan Source Artifact(s)." in output
    assert "Dry run only; pass --execute to delete." in output
    assert "payload" not in output


def test_imports_purge_failed_execute_forwards_all_failed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "ImportCatalog", FakeImportCatalog)

    cli.main(["imports", "purge-failed", "--execute", "--all-failed"])

    output = capsys.readouterr().out
    assert FakeImportCatalog.purge_dry_run is False
    assert FakeImportCatalog.purge_all_failed is True
    assert output.startswith("Deleted 1 failed Extraction(s)")
    assert "Dry run" not in output


class FakeUobRefNoBackfill:
    dry_run: bool | None = None

    def __init__(self, _database: FakeDatabase) -> None:
        pass

    def run(self, *, dry_run: bool = True) -> UobRefNoBackfillReport:
        type(self).dry_run = dry_run
        return UobRefNoBackfillReport(
            rewritten_transaction_ids=(uuid4(),),
            skipped_empty_transaction_ids=(),
            dry_run=dry_run,
        )


def test_jev_requeue_failed_defaults_to_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: dict[str, bool] = {}

    def fake_requeue(_database: object, _queue: object, *, apply: bool) -> JevRequeueReport:
        calls["apply"] = apply
        return JevRequeueReport(
            failed_before=4,
            active_before=1,
            would_requeue=3,
            failed_after=4,
            active_after=1,
            requeued=0,
            applied=apply,
        )

    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "requeue_failed_categorizations", fake_requeue)

    cli.main(["jev", "requeue-failed"])

    output = capsys.readouterr().out
    assert calls["apply"] is False
    assert "before failed=4 active=1" in output
    assert "would_requeue=3" in output
    assert "after failed=4 active=1 requeued=0" in output


def test_jev_requeue_failed_apply_prints_after_counts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: dict[str, bool] = {}

    def fake_requeue(_database: object, _queue: object, *, apply: bool) -> JevRequeueReport:
        calls["apply"] = apply
        return JevRequeueReport(
            failed_before=4,
            active_before=1,
            would_requeue=3,
            failed_after=4,
            active_after=4,
            requeued=3,
            applied=apply,
        )

    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "requeue_failed_categorizations", fake_requeue)

    cli.main(["jev", "requeue-failed", "--apply"])

    output = capsys.readouterr().out
    assert calls["apply"] is True
    assert "before failed=4 active=1" in output
    assert "after failed=4 active=4 requeued=3" in output
    assert "would_requeue" not in output


def test_uob_strip_ref_no_defaults_to_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "UobRefNoBackfill", FakeUobRefNoBackfill)

    cli.main(["uob", "strip-ref-no"])

    output = capsys.readouterr().out
    assert FakeUobRefNoBackfill.dry_run is True
    assert "Would rewrite 1 UOB Counterparty value(s)." in output
    assert "Dry run only; pass --execute to apply audited Corrections." in output
    assert "Ref No." not in output
    assert "DIN TAI FUNG" not in output


def test_uob_strip_ref_no_execute_applies_corrections(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "UobRefNoBackfill", FakeUobRefNoBackfill)

    cli.main(["uob", "strip-ref-no", "--execute"])

    output = capsys.readouterr().out
    assert FakeUobRefNoBackfill.dry_run is False
    assert output.startswith("Rewrote 1 UOB Counterparty value(s).")
    assert "Dry run" not in output
    assert "DIN TAI FUNG" not in output


class FakeStatementReextractor:
    artifact_ids: tuple[UUID, ...] | None = None

    def __init__(
        self, _database: FakeDatabase, _extraction: object, _adapters: object, _queue: object
    ) -> None:
        pass

    def reextract(self, artifact_ids: tuple[UUID, ...]) -> tuple[StatementReextractReport, ...]:
        type(self).artifact_ids = artifact_ids
        return tuple(
            StatementReextractReport(
                artifact_id=artifact_id,
                action=StatementReextractAction.VERSION_UNCHANGED,
                extraction_id=artifact_id,
                status="failed",
                claim_count=0,
                enqueued_reconciliation=False,
            )
            for artifact_id in artifact_ids
        )


def test_statements_reextract_requires_an_artifact_id() -> None:
    with pytest.raises(SystemExit):
        cli.main(["statements", "reextract"])


def test_statements_reextract_repeats_artifact_ids_and_prints_the_version_noop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = uuid4()
    second = uuid4()
    monkeypatch.setattr(
        cli,
        "Settings",
        lambda: Settings(
            artifact_root=tmp_path / "artifacts",
            statement_password_root=tmp_path / "passwords",
        ),
    )
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "StatementReextractor", FakeStatementReextractor)

    cli.main(
        [
            "statements",
            "reextract",
            "--artifact-id",
            str(first),
            "--artifact-id",
            str(second),
        ]
    )

    output = capsys.readouterr().out
    assert FakeStatementReextractor.artifact_ids == (first, second)
    assert output == (
        f"artifact_id={first} parser version bump required\n"
        f"artifact_id={second} parser version bump required\n"
    )


def test_jev_backfill_memory_defaults_to_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: dict[str, bool] = {}

    def fake_backfill(_database: object, *, apply: bool) -> MemoryBackfillReport:
        calls["apply"] = apply
        return MemoryBackfillReport(
            rules_before=2,
            would_write=1,
            would_clear=0,
            rules_after=2,
            written=0,
            cleared=0,
            applied=apply,
        )

    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "backfill_merchant_memory", fake_backfill)

    cli.main(["jev", "backfill-memory"])

    output = capsys.readouterr().out
    assert calls["apply"] is False
    assert "before rules=2" in output
    assert "would_write=1 would_clear=0" in output
    assert "after rules=2" in output
    assert "written=" not in output


def test_jev_eval_threshold_is_read_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fake_report(_database: object) -> str:
        return "threshold=0.50 coverage=1.000 precision=1.000 covered=1 total=1"

    monkeypatch.setattr(cli, "Settings", lambda: Settings(artifact_root=tmp_path / "artifacts"))
    monkeypatch.setattr(cli, "Database", FakeDatabase)
    monkeypatch.setattr(cli, "eval_threshold_report", fake_report)

    cli.main(["jev", "eval-threshold"])

    output = capsys.readouterr().out
    assert "precision=1.000" in output
    assert "coverage=1.000" in output
