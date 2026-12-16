# Load a local .env file (if present) before any module reads configuration.
# Variables already set in the environment (e.g. by Docker) take precedence.
from dotenv import load_dotenv

load_dotenv(override=False)
