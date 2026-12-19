"""Process exit codes of the irides CLI."""

EXIT_OK = 0
EXIT_ERROR = 1  # also: describe --continue-on-error and no table could be described
EXIT_AI_FAILURE = 3  # --fail-on-ai-error and AI generation failed for >= 1 table
