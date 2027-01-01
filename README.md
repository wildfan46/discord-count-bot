# Discord Count Bot

[![CI/CD](https://github.com/wildfan46/discord-count-bot/actions/workflows/deploy-lambda.yml/badge.svg)](https://github.com/wildfan46/discord-count-bot/actions/workflows/deploy-lambda.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A serverless Discord counting bot implemented as an AWS Lambda function.

## Features

- Responds to counting messages in a Discord channel.
- Maintains count state using DynamoDB.
- Designed for low-cost, scalable operation on AWS Lambda.

## Prerequisites

- Python 3.8 or higher
- pip (Python package manager)
- AWS account with Lambda permissions
- Discord account and bot token
- (Optional) AWS CLI configured for deployment

## Installation

1. **Clone the repository:**
    ```sh
    git clone https://github.com/wildfan46/discord-count-bot.git
    cd discord-count-bot
    ```

2. **Install dependencies:**
    ```sh
    pip install -r src/requirements.txt
    ```

## Configuration

1. **Create a Discord Bot:**
    - Go to the [Discord Developer Portal](https://discord.com/developers/applications).
    - Create a new application and add a bot.
    - Copy the bot token.

2. **Set Environment Variables:**
    - Required:
        - `DISCORD_TOKEN`: Your Discord bot token.
        - `CHANNEL_ID`: The Discord channel ID for counting.
        - `TABLE_NAME`: DynamoDB table name (default: `discord-counts`).
    - (For Lambda) Set these in the Lambda environment variables.

## Usage

### Running Locally

1. Set environment variables in your shell or a `.env` file.
2. Run the bot:
    ```sh
    python src/main.py
    ```

### Deploying to AWS Lambda

1. **Build and Deploy with AWS SAM:**
    ```sh
    sam build
    sam deploy --stack-name <stack-name> --s3-bucket <bucket-name> --capabilities CAPABILITY_IAM
    ```
    - Replace `<stack-name>` and `<bucket-name>` with your values.
    - Set environment variables in the Lambda configuration.

2. **GitHub Actions Deployment:**
    - On push to `main`, the workflow in `.github/workflows/deploy-lambda.yml` will:
        - Build and deploy the Lambda using AWS SAM.
        - Use OIDC for AWS credentials.

### Updating the slash commands in Discord

Discord only shows a new slash-command option after the command is updated
through its API. `scripts/register_commands.py` adds the optional `location`
option to the existing `/log` command and leaves its other options as they
are. It reads credentials from environment variables, so nothing secret is
committed:

```sh
export DISCORD_APP_ID=...      # Developer Portal > General Information
export DISCORD_BOT_TOKEN=...   # Developer Portal > Bot
# export DISCORD_GUILD_ID=...  # only if /log is registered to one server
python scripts/register_commands.py --dry-run   # preview
python scripts/register_commands.py             # apply
```

Running it again is safe: it does nothing once `location` is there.

### Witty replies refreshed daily by Gemini

The line the bot adds after each `/log` comes from the DynamoDB table
(PK `QUIPS`, SK `TIER#<tier>#<nn>`), where tier `1` is one drink, `2` is two
to four and `5` is five or more. A second function,
`discord-count-quip-refresher` (`quip_refresher/refresh.py`), runs every day
at 10:00 UTC (4 AM Central, 5 AM during daylight saving time), asks Google Gemini for 10 new lines per tier and overwrites
those slots. A line that is too long, has a link or an @ mention, or uses a
placeholder other than `{name}` is skipped, and its slot keeps the previous
line. If the table has no lines for a tier, or the read fails, the bot uses
its built-in lines, so `/log` always answers.

Setup, once:

1. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Store it in Parameter Store as a SecureString:
    ```sh
    aws ssm put-parameter --name /discord-count-bot/prod/GEMINI_API_KEY \
      --type SecureString --value '<your key>'
    ```
3. After the stack deploys, fill the table once instead of waiting for 4 AM:
    ```sh
    aws lambda invoke --function-name discord-count-quip-refresher out.json && cat out.json
    ```

The model is set by `GEMINI_MODEL` in `template.yaml` (default
`gemini-3.8-flash`), how much it thinks by `GEMINI_THINKING_LEVEL` (default
`low`, which keeps the call fast), and the number of lines per tier by
`QUIPS_PER_TIER`.

## Contributing

Contributions are welcome! Please open issues or pull requests for improvements or bug fixes.

## License

This project is licensed under the MIT License. See the `LICENSE` file for details.