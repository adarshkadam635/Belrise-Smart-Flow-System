"""
Build the fixed process / operation catalogue the Master Data Admin works from.

The shop floor never invents processes: Bending, Pressing, Welding, Painting,
PDI and Dispatch exist up front, and so do every operation and welding stage
underneath them.  The Master Data Admin's job is to hang products and sub-parts
off that skeleton, not to type it in.

Safe to run repeatedly - nothing already present is overwritten except the
structural flags this command owns.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.constants import (
    PAINTING_OPERATIONS,
    PRESSING_OPERATIONS,
    WELDING_STAGE_COUNT,
    ProcessCode,
)
from apps.master_data.models import Operation, OperationStage, Process

#: code, name, sequence, accent, stage-wise?, consumables?, works on major part?
PROCESSES = [
    (ProcessCode.BENDING, "Bending", 1, "#16A34A", False, False, False),
    (ProcessCode.PRESSING, "Pressing", 2, "#2563EB", False, False, False),
    (ProcessCode.WELDING, "Welding", 3, "#F59E0B", True, False, False),
    (ProcessCode.PAINTING, "Painting", 4, "#0E9F8E", False, True, True),
    (ProcessCode.PDI, "PDI", 5, "#1D4ED8", False, False, True),
    (ProcessCode.DISPATCH, "Dispatch", 6, "#7C3AED", False, False, True),
]

#: The operation a sub-part is booked against when its process is not split
#: into operations.  Pressing and Painting are split, so they have none.
DEFAULT_OPERATIONS = {
    ProcessCode.BENDING: ("OP-BND-DEFAULT", "Bending"),
    ProcessCode.WELDING: ("OP-WLD-DEFAULT", "Welding"),
    ProcessCode.PDI: ("OP-PDI-DEFAULT", "PDI Inspection"),
    ProcessCode.DISPATCH: ("OP-DSP-DEFAULT", "Packing & Dispatch"),
}

#: Processes that are subdivided into named operations.
PROCESS_OPERATIONS = {
    ProcessCode.PRESSING: PRESSING_OPERATIONS,
    ProcessCode.PAINTING: PAINTING_OPERATIONS,
}


class Command(BaseCommand):
    help = "Create the fixed process, operation and welding-stage catalogue."

    @transaction.atomic
    def handle(self, *args, **options):
        processes = self._processes()
        self._operations(processes)
        self._welding_stages(processes[ProcessCode.WELDING])
        self.stdout.write(self.style.SUCCESS("Process catalogue is up to date."))

    # ------------------------------------------------------------------
    def _processes(self) -> dict[str, Process]:
        processes: dict[str, Process] = {}
        for code, name, seq, accent, stages, consumables, major in PROCESSES:
            process, created = Process.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "sequence": seq,
                    "workspace_label": f"Sub Admin - {name}",
                    "accent_color": accent,
                },
            )
            # These flags describe how the process is *built*, so this command
            # owns them even for a process that already existed.
            process.sequence = seq
            # PDI used to cover dispatch as well.  Now that Dispatch is its own
            # process, leaving the old name would put "PDI & Dispatch" next to
            # "Dispatch" in the builder.
            if code == ProcessCode.PDI and process.name == "PDI & Dispatch":
                process.name = name
                process.workspace_label = f"Sub Admin - {name}"
                process.save(update_fields=["name", "workspace_label"])
            process.requires_stages = stages
            process.tracks_consumables = consumables
            process.builds_major_part = major
            process.save(update_fields=[
                "sequence", "requires_stages", "tracks_consumables", "builds_major_part",
            ])
            processes[code] = process
            if created:
                self.stdout.write(f"  + process {name}")
        return processes

    # ------------------------------------------------------------------
    def _operations(self, processes: dict[str, Process]) -> None:
        for code, (op_code, op_name) in DEFAULT_OPERATIONS.items():
            process = processes[code]
            operation, created = Operation.objects.get_or_create(
                code=op_code,
                defaults={"name": op_name, "process": process, "sequence": 1},
            )
            if process.default_operation_id != operation.pk:
                process.default_operation = operation
                process.save(update_fields=["default_operation"])
            if created:
                self.stdout.write(f"  + operation {op_code} ({op_name})")

        for code, rows in PROCESS_OPERATIONS.items():
            process = processes[code]
            for seq, (op_code, op_name) in enumerate(rows, start=1):
                operation, created = Operation.objects.get_or_create(
                    code=op_code,
                    defaults={"name": op_name, "process": process, "sequence": seq},
                )
                # Only these subdivide their process in the builder.
                if not operation.is_process_step:
                    operation.is_process_step = True
                    operation.save(update_fields=["is_process_step"])
                if created:
                    self.stdout.write(f"  + operation {op_code} ({op_name})")

    # ------------------------------------------------------------------
    def _welding_stages(self, welding: Process) -> None:
        """Welding runs stage-wise: seven process-wide stages, renameable later."""
        for seq in range(1, WELDING_STAGE_COUNT + 1):
            _, created = OperationStage.objects.get_or_create(
                process=welding, operation=None, sequence=seq,
                defaults={"name": f"Stage {seq}"},
            )
            if created:
                self.stdout.write(f"  + welding Stage {seq}")
