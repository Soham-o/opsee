terraform {
  required_version = ">= 1.13.0, < 2.0.0"

  required_providers {
    github = {
      source  = "integrations/github"
      version = "6.12.1"
    }
  }

  # The state lists every setting. It is encrypted before it is written, and an unencrypted state is refused.
  encryption {
    key_provider "pbkdf2" "passphrase" {
      passphrase = var.state_passphrase
    }
    method "aes_gcm" "main" {
      keys = key_provider.pbkdf2.passphrase
    }
    state {
      method   = method.aes_gcm.main
      enforced = true
    }
    plan {
      method   = method.aes_gcm.main
      enforced = true
    }
  }
}

provider "github" {
  owner = "Soham-o"
}
