# Stage 1 of 3: the DOKS cluster and its node pools. DigitalOcean provider only.
#
# The platform and workloads stacks read this cluster through the digitalocean_kubernetes_cluster
# data source, never through a kubeconfig context, so none of them can touch do-ams3-tally.

terraform {
  required_version = "~> 1.17.3"

  # State in the existing Spaces bucket (shared with TerraFormTally, new keys). Credentials come
  # from AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY, which scripts/demo.py maps from the Spaces pair.
  backend "s3" {
    endpoints = { s3 = "https://ams3.digitaloceanspaces.com" }
    bucket    = "tally-terraform-state"
    key       = "kubescryer-demo/cluster"

    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_region_validation      = true
    skip_s3_checksum            = true
    region                      = "us-east-1"
    use_lockfile                = true
  }

  required_providers {
    digitalocean = {
      source  = "digitalocean/digitalocean"
      version = "~> 2.111"
    }
  }
}

provider "digitalocean" {}

resource "digitalocean_kubernetes_cluster" "demo" {
  name    = var.cluster_name
  region  = var.region
  version = var.kubernetes_version

  ha            = false # explicit: the provider defaults HA on from 1.36, which costs $40/month
  auto_upgrade  = false # upgrades only through this file
  surge_upgrade = false # strict-pdb would block a surge upgrade anyway

  # On destroy, also delete the load balancers and volumes Kubernetes created, so nothing billable
  # outlives the cluster.
  destroy_all_associated_resources = true

  tags = var.tags

  node_pool {
    name       = "workers"
    size       = var.workers_size
    node_count = var.workers_count
    labels     = { pool = "workers" }
    tags       = var.tags
  }
}
