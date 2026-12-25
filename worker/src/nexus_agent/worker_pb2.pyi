import datetime

from google.protobuf import duration_pb2 as _duration_pb2
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class GpuHealth(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    GPU_HEALTH_UNSPECIFIED: _ClassVar[GpuHealth]
    GPU_HEALTH_HEALTHY: _ClassVar[GpuHealth]
    GPU_HEALTH_DEGRADED: _ClassVar[GpuHealth]
    GPU_HEALTH_UNHEALTHY: _ClassVar[GpuHealth]
    GPU_HEALTH_MISSING: _ClassVar[GpuHealth]
GPU_HEALTH_UNSPECIFIED: GpuHealth
GPU_HEALTH_HEALTHY: GpuHealth
GPU_HEALTH_DEGRADED: GpuHealth
GPU_HEALTH_UNHEALTHY: GpuHealth
GPU_HEALTH_MISSING: GpuHealth

class RegisterRequest(_message.Message):
    __slots__ = ("bootstrap_token", "certificate_signing_request", "inventory", "agent_version")
    BOOTSTRAP_TOKEN_FIELD_NUMBER: _ClassVar[int]
    CERTIFICATE_SIGNING_REQUEST_FIELD_NUMBER: _ClassVar[int]
    INVENTORY_FIELD_NUMBER: _ClassVar[int]
    AGENT_VERSION_FIELD_NUMBER: _ClassVar[int]
    bootstrap_token: str
    certificate_signing_request: bytes
    inventory: Inventory
    agent_version: str
    def __init__(self, bootstrap_token: _Optional[str] = ..., certificate_signing_request: _Optional[bytes] = ..., inventory: _Optional[_Union[Inventory, _Mapping]] = ..., agent_version: _Optional[str] = ...) -> None: ...

class RegisterResponse(_message.Message):
    __slots__ = ("node_id", "certificate_chain", "not_after")
    NODE_ID_FIELD_NUMBER: _ClassVar[int]
    CERTIFICATE_CHAIN_FIELD_NUMBER: _ClassVar[int]
    NOT_AFTER_FIELD_NUMBER: _ClassVar[int]
    node_id: str
    certificate_chain: bytes
    not_after: _timestamp_pb2.Timestamp
    def __init__(self, node_id: _Optional[str] = ..., certificate_chain: _Optional[bytes] = ..., not_after: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class RenewCertificateRequest(_message.Message):
    __slots__ = ("certificate_signing_request",)
    CERTIFICATE_SIGNING_REQUEST_FIELD_NUMBER: _ClassVar[int]
    certificate_signing_request: bytes
    def __init__(self, certificate_signing_request: _Optional[bytes] = ...) -> None: ...

class RenewCertificateResponse(_message.Message):
    __slots__ = ("certificate_chain", "not_after")
    CERTIFICATE_CHAIN_FIELD_NUMBER: _ClassVar[int]
    NOT_AFTER_FIELD_NUMBER: _ClassVar[int]
    certificate_chain: bytes
    not_after: _timestamp_pb2.Timestamp
    def __init__(self, certificate_chain: _Optional[bytes] = ..., not_after: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class AgentMessage(_message.Message):
    __slots__ = ("sequence", "session_id", "observed_at", "hello", "heartbeat", "inventory", "container", "gpu_event", "command_result")
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    OBSERVED_AT_FIELD_NUMBER: _ClassVar[int]
    HELLO_FIELD_NUMBER: _ClassVar[int]
    HEARTBEAT_FIELD_NUMBER: _ClassVar[int]
    INVENTORY_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    GPU_EVENT_FIELD_NUMBER: _ClassVar[int]
    COMMAND_RESULT_FIELD_NUMBER: _ClassVar[int]
    sequence: int
    session_id: str
    observed_at: _timestamp_pb2.Timestamp
    hello: Hello
    heartbeat: Heartbeat
    inventory: Inventory
    container: ContainerReport
    gpu_event: GpuEvent
    command_result: CommandResult
    def __init__(self, sequence: _Optional[int] = ..., session_id: _Optional[str] = ..., observed_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., hello: _Optional[_Union[Hello, _Mapping]] = ..., heartbeat: _Optional[_Union[Heartbeat, _Mapping]] = ..., inventory: _Optional[_Union[Inventory, _Mapping]] = ..., container: _Optional[_Union[ContainerReport, _Mapping]] = ..., gpu_event: _Optional[_Union[GpuEvent, _Mapping]] = ..., command_result: _Optional[_Union[CommandResult, _Mapping]] = ...) -> None: ...

class ControlMessage(_message.Message):
    __slots__ = ("sequence", "hello_ack", "ack", "stop", "settings", "request_inventory")
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    HELLO_ACK_FIELD_NUMBER: _ClassVar[int]
    ACK_FIELD_NUMBER: _ClassVar[int]
    STOP_FIELD_NUMBER: _ClassVar[int]
    SETTINGS_FIELD_NUMBER: _ClassVar[int]
    REQUEST_INVENTORY_FIELD_NUMBER: _ClassVar[int]
    sequence: int
    hello_ack: HelloAck
    ack: Ack
    stop: StopContainers
    settings: Settings
    request_inventory: RequestInventory
    def __init__(self, sequence: _Optional[int] = ..., hello_ack: _Optional[_Union[HelloAck, _Mapping]] = ..., ack: _Optional[_Union[Ack, _Mapping]] = ..., stop: _Optional[_Union[StopContainers, _Mapping]] = ..., settings: _Optional[_Union[Settings, _Mapping]] = ..., request_inventory: _Optional[_Union[RequestInventory, _Mapping]] = ...) -> None: ...

class Hello(_message.Message):
    __slots__ = ("agent_version", "protocol_version", "inventory", "containers")
    AGENT_VERSION_FIELD_NUMBER: _ClassVar[int]
    PROTOCOL_VERSION_FIELD_NUMBER: _ClassVar[int]
    INVENTORY_FIELD_NUMBER: _ClassVar[int]
    CONTAINERS_FIELD_NUMBER: _ClassVar[int]
    agent_version: str
    protocol_version: int
    inventory: Inventory
    containers: _containers.RepeatedCompositeFieldContainer[ContainerReport]
    def __init__(self, agent_version: _Optional[str] = ..., protocol_version: _Optional[int] = ..., inventory: _Optional[_Union[Inventory, _Mapping]] = ..., containers: _Optional[_Iterable[_Union[ContainerReport, _Mapping]]] = ...) -> None: ...

class HelloAck(_message.Message):
    __slots__ = ("settings", "expected_attempt_ids")
    SETTINGS_FIELD_NUMBER: _ClassVar[int]
    EXPECTED_ATTEMPT_IDS_FIELD_NUMBER: _ClassVar[int]
    settings: Settings
    expected_attempt_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, settings: _Optional[_Union[Settings, _Mapping]] = ..., expected_attempt_ids: _Optional[_Iterable[str]] = ...) -> None: ...

class Ack(_message.Message):
    __slots__ = ("up_to_sequence",)
    UP_TO_SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    up_to_sequence: int
    def __init__(self, up_to_sequence: _Optional[int] = ...) -> None: ...

class RequestInventory(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class Settings(_message.Message):
    __slots__ = ("heartbeat_interval", "sample_interval", "gpu_temperature_limit_c")
    HEARTBEAT_INTERVAL_FIELD_NUMBER: _ClassVar[int]
    SAMPLE_INTERVAL_FIELD_NUMBER: _ClassVar[int]
    GPU_TEMPERATURE_LIMIT_C_FIELD_NUMBER: _ClassVar[int]
    heartbeat_interval: _duration_pb2.Duration
    sample_interval: _duration_pb2.Duration
    gpu_temperature_limit_c: float
    def __init__(self, heartbeat_interval: _Optional[_Union[datetime.timedelta, _duration_pb2.Duration, _Mapping]] = ..., sample_interval: _Optional[_Union[datetime.timedelta, _duration_pb2.Duration, _Mapping]] = ..., gpu_temperature_limit_c: _Optional[float] = ...) -> None: ...

class Inventory(_message.Message):
    __slots__ = ("version", "hostname", "kubernetes_node_name", "cpu_total_millis", "cpu_allocatable_millis", "memory_total_bytes", "memory_allocatable_bytes", "disk_total_bytes", "gpus", "networks", "links", "labels", "simulated")
    class LabelsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    VERSION_FIELD_NUMBER: _ClassVar[int]
    HOSTNAME_FIELD_NUMBER: _ClassVar[int]
    KUBERNETES_NODE_NAME_FIELD_NUMBER: _ClassVar[int]
    CPU_TOTAL_MILLIS_FIELD_NUMBER: _ClassVar[int]
    CPU_ALLOCATABLE_MILLIS_FIELD_NUMBER: _ClassVar[int]
    MEMORY_TOTAL_BYTES_FIELD_NUMBER: _ClassVar[int]
    MEMORY_ALLOCATABLE_BYTES_FIELD_NUMBER: _ClassVar[int]
    DISK_TOTAL_BYTES_FIELD_NUMBER: _ClassVar[int]
    GPUS_FIELD_NUMBER: _ClassVar[int]
    NETWORKS_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    LABELS_FIELD_NUMBER: _ClassVar[int]
    SIMULATED_FIELD_NUMBER: _ClassVar[int]
    version: int
    hostname: str
    kubernetes_node_name: str
    cpu_total_millis: int
    cpu_allocatable_millis: int
    memory_total_bytes: int
    memory_allocatable_bytes: int
    disk_total_bytes: int
    gpus: _containers.RepeatedCompositeFieldContainer[Gpu]
    networks: _containers.RepeatedCompositeFieldContainer[NetworkInterface]
    links: _containers.RepeatedCompositeFieldContainer[GpuLink]
    labels: _containers.ScalarMap[str, str]
    simulated: bool
    def __init__(self, version: _Optional[int] = ..., hostname: _Optional[str] = ..., kubernetes_node_name: _Optional[str] = ..., cpu_total_millis: _Optional[int] = ..., cpu_allocatable_millis: _Optional[int] = ..., memory_total_bytes: _Optional[int] = ..., memory_allocatable_bytes: _Optional[int] = ..., disk_total_bytes: _Optional[int] = ..., gpus: _Optional[_Iterable[_Union[Gpu, _Mapping]]] = ..., networks: _Optional[_Iterable[_Union[NetworkInterface, _Mapping]]] = ..., links: _Optional[_Iterable[_Union[GpuLink, _Mapping]]] = ..., labels: _Optional[_Mapping[str, str]] = ..., simulated: _Optional[bool] = ...) -> None: ...

class Gpu(_message.Message):
    __slots__ = ("uuid", "index", "model", "architecture", "memory_total_bytes", "driver_version", "cuda_version")
    UUID_FIELD_NUMBER: _ClassVar[int]
    INDEX_FIELD_NUMBER: _ClassVar[int]
    MODEL_FIELD_NUMBER: _ClassVar[int]
    ARCHITECTURE_FIELD_NUMBER: _ClassVar[int]
    MEMORY_TOTAL_BYTES_FIELD_NUMBER: _ClassVar[int]
    DRIVER_VERSION_FIELD_NUMBER: _ClassVar[int]
    CUDA_VERSION_FIELD_NUMBER: _ClassVar[int]
    uuid: str
    index: int
    model: str
    architecture: str
    memory_total_bytes: int
    driver_version: str
    cuda_version: str
    def __init__(self, uuid: _Optional[str] = ..., index: _Optional[int] = ..., model: _Optional[str] = ..., architecture: _Optional[str] = ..., memory_total_bytes: _Optional[int] = ..., driver_version: _Optional[str] = ..., cuda_version: _Optional[str] = ...) -> None: ...

class NetworkInterface(_message.Message):
    __slots__ = ("name", "address", "speed_mbps", "rdma")
    NAME_FIELD_NUMBER: _ClassVar[int]
    ADDRESS_FIELD_NUMBER: _ClassVar[int]
    SPEED_MBPS_FIELD_NUMBER: _ClassVar[int]
    RDMA_FIELD_NUMBER: _ClassVar[int]
    name: str
    address: str
    speed_mbps: int
    rdma: bool
    def __init__(self, name: _Optional[str] = ..., address: _Optional[str] = ..., speed_mbps: _Optional[int] = ..., rdma: _Optional[bool] = ...) -> None: ...

class GpuLink(_message.Message):
    __slots__ = ("gpu_a", "gpu_b", "kind")
    class Kind(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        KIND_UNSPECIFIED: _ClassVar[GpuLink.Kind]
        KIND_NVLINK: _ClassVar[GpuLink.Kind]
        KIND_SAME_SWITCH: _ClassVar[GpuLink.Kind]
        KIND_SAME_CPU: _ClassVar[GpuLink.Kind]
        KIND_CROSS_CPU: _ClassVar[GpuLink.Kind]
    KIND_UNSPECIFIED: GpuLink.Kind
    KIND_NVLINK: GpuLink.Kind
    KIND_SAME_SWITCH: GpuLink.Kind
    KIND_SAME_CPU: GpuLink.Kind
    KIND_CROSS_CPU: GpuLink.Kind
    GPU_A_FIELD_NUMBER: _ClassVar[int]
    GPU_B_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    gpu_a: int
    gpu_b: int
    kind: GpuLink.Kind
    def __init__(self, gpu_a: _Optional[int] = ..., gpu_b: _Optional[int] = ..., kind: _Optional[_Union[GpuLink.Kind, str]] = ...) -> None: ...

class Heartbeat(_message.Message):
    __slots__ = ("inventory_version", "memory_available_bytes", "disk_free_bytes", "cpu_utilization_pct", "gpus", "containers_reconciled")
    INVENTORY_VERSION_FIELD_NUMBER: _ClassVar[int]
    MEMORY_AVAILABLE_BYTES_FIELD_NUMBER: _ClassVar[int]
    DISK_FREE_BYTES_FIELD_NUMBER: _ClassVar[int]
    CPU_UTILIZATION_PCT_FIELD_NUMBER: _ClassVar[int]
    GPUS_FIELD_NUMBER: _ClassVar[int]
    CONTAINERS_RECONCILED_FIELD_NUMBER: _ClassVar[int]
    inventory_version: int
    memory_available_bytes: int
    disk_free_bytes: int
    cpu_utilization_pct: float
    gpus: _containers.RepeatedCompositeFieldContainer[GpuSample]
    containers_reconciled: bool
    def __init__(self, inventory_version: _Optional[int] = ..., memory_available_bytes: _Optional[int] = ..., disk_free_bytes: _Optional[int] = ..., cpu_utilization_pct: _Optional[float] = ..., gpus: _Optional[_Iterable[_Union[GpuSample, _Mapping]]] = ..., containers_reconciled: _Optional[bool] = ...) -> None: ...

class GpuSample(_message.Message):
    __slots__ = ("uuid", "health", "memory_used_bytes", "utilization_pct", "temperature_c", "power_watts", "uncorrectable_ecc_errors")
    UUID_FIELD_NUMBER: _ClassVar[int]
    HEALTH_FIELD_NUMBER: _ClassVar[int]
    MEMORY_USED_BYTES_FIELD_NUMBER: _ClassVar[int]
    UTILIZATION_PCT_FIELD_NUMBER: _ClassVar[int]
    TEMPERATURE_C_FIELD_NUMBER: _ClassVar[int]
    POWER_WATTS_FIELD_NUMBER: _ClassVar[int]
    UNCORRECTABLE_ECC_ERRORS_FIELD_NUMBER: _ClassVar[int]
    uuid: str
    health: GpuHealth
    memory_used_bytes: int
    utilization_pct: float
    temperature_c: float
    power_watts: float
    uncorrectable_ecc_errors: int
    def __init__(self, uuid: _Optional[str] = ..., health: _Optional[_Union[GpuHealth, str]] = ..., memory_used_bytes: _Optional[int] = ..., utilization_pct: _Optional[float] = ..., temperature_c: _Optional[float] = ..., power_watts: _Optional[float] = ..., uncorrectable_ecc_errors: _Optional[int] = ...) -> None: ...

class GpuEvent(_message.Message):
    __slots__ = ("uuid", "health", "reason")
    UUID_FIELD_NUMBER: _ClassVar[int]
    HEALTH_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    uuid: str
    health: GpuHealth
    reason: str
    def __init__(self, uuid: _Optional[str] = ..., health: _Optional[_Union[GpuHealth, str]] = ..., reason: _Optional[str] = ...) -> None: ...

class ContainerReport(_message.Message):
    __slots__ = ("attempt_id", "fencing_token", "node_rank", "container_id", "state", "gpu_uuids", "exit_code", "out_of_memory_killed")
    class State(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        STATE_UNSPECIFIED: _ClassVar[ContainerReport.State]
        STATE_RUNNING: _ClassVar[ContainerReport.State]
        STATE_EXITED: _ClassVar[ContainerReport.State]
    STATE_UNSPECIFIED: ContainerReport.State
    STATE_RUNNING: ContainerReport.State
    STATE_EXITED: ContainerReport.State
    ATTEMPT_ID_FIELD_NUMBER: _ClassVar[int]
    FENCING_TOKEN_FIELD_NUMBER: _ClassVar[int]
    NODE_RANK_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    GPU_UUIDS_FIELD_NUMBER: _ClassVar[int]
    EXIT_CODE_FIELD_NUMBER: _ClassVar[int]
    OUT_OF_MEMORY_KILLED_FIELD_NUMBER: _ClassVar[int]
    attempt_id: str
    fencing_token: int
    node_rank: int
    container_id: str
    state: ContainerReport.State
    gpu_uuids: _containers.RepeatedScalarFieldContainer[str]
    exit_code: int
    out_of_memory_killed: bool
    def __init__(self, attempt_id: _Optional[str] = ..., fencing_token: _Optional[int] = ..., node_rank: _Optional[int] = ..., container_id: _Optional[str] = ..., state: _Optional[_Union[ContainerReport.State, str]] = ..., gpu_uuids: _Optional[_Iterable[str]] = ..., exit_code: _Optional[int] = ..., out_of_memory_killed: _Optional[bool] = ...) -> None: ...

class StopContainers(_message.Message):
    __slots__ = ("command_id", "attempt_ids", "grace_period")
    COMMAND_ID_FIELD_NUMBER: _ClassVar[int]
    ATTEMPT_IDS_FIELD_NUMBER: _ClassVar[int]
    GRACE_PERIOD_FIELD_NUMBER: _ClassVar[int]
    command_id: str
    attempt_ids: _containers.RepeatedScalarFieldContainer[str]
    grace_period: _duration_pb2.Duration
    def __init__(self, command_id: _Optional[str] = ..., attempt_ids: _Optional[_Iterable[str]] = ..., grace_period: _Optional[_Union[datetime.timedelta, _duration_pb2.Duration, _Mapping]] = ...) -> None: ...

class CommandResult(_message.Message):
    __slots__ = ("command_id", "success", "error")
    COMMAND_ID_FIELD_NUMBER: _ClassVar[int]
    SUCCESS_FIELD_NUMBER: _ClassVar[int]
    ERROR_FIELD_NUMBER: _ClassVar[int]
    command_id: str
    success: bool
    error: str
    def __init__(self, command_id: _Optional[str] = ..., success: _Optional[bool] = ..., error: _Optional[str] = ...) -> None: ...
