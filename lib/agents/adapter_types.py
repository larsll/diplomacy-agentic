"""Shared error types for model adapters."""


class AgentMalformedOutputError(ValueError):
    """Raised when a model response does not contain the required tool use."""


class AgentTimeoutError(TimeoutError):
    """Raised when a model invocation exceeds its configured timeout."""


class AgentBusyError(RuntimeError):
    """Raised when the Runtime's agent is still busy with an earlier, abandoned request."""


class BedrockThrottlingError(RuntimeError):
    """Raised when Bedrock throttles an AgentCore Harness invocation."""


class ModelDeadlineError(BedrockThrottlingError):
    """Raised when the Runtime's call deadline ended a model call that never answered.

    It is retried like throttling, but is reported as a timeout so an operator can tell a call limit
    that is too short from a throttled model.
    """


class ProviderConfigurationError(RuntimeError):
    """Raised when an external provider is disabled, unbound, or has unusable credentials."""


class ProviderAuthenticationError(RuntimeError):
    """Raised when an external provider rejects the credential even after one refresh."""


class ProviderPolicyViolationError(RuntimeError):
    """Raised when a provider rejects the request as violating its usage policy."""
