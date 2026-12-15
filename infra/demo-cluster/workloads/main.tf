# Stage 3 of 3: the apps. Online Boutique and podinfo are Helm releases; everything else is the
# plain YAML under k8s/<namespace>/<app>/ (the same files work with kubectl apply on kind).
# Healthy apps are in manifests.tf, deliberate faults in chaos.tf (var.enable_chaos).

terraform {
  required_version = "~> 1.17.3"

  backend "s3" {
    endpoints = { s3 = "https://ams3.digitaloceanspaces.com" }
    bucket    = "tally-terraform-state"
    key       = "kubescryer-demo/workloads"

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
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.6"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.3"
    }
  }
}

provider "digitalocean" {}

# Credentials come from the cluster itself, never from ~/.kube/config, so this stack can only
# ever talk to scryer-demo.
data "digitalocean_kubernetes_cluster" "demo" {
  name = var.cluster_name
}

locals {
  kube = data.digitalocean_kubernetes_cluster.demo.kube_config[0]
}

provider "kubernetes" {
  host                   = data.digitalocean_kubernetes_cluster.demo.endpoint
  token                  = local.kube.token
  cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
}

provider "helm" {
  kubernetes = {
    host                   = data.digitalocean_kubernetes_cluster.demo.endpoint
    token                  = local.kube.token
    cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
  }
}


# The ingress IP comes from the platform stack's state, for the <name>.<ip>.nip.io hosts.
data "terraform_remote_state" "platform" {
  backend = "s3"
  config = {
    endpoints = { s3 = "https://ams3.digitaloceanspaces.com" }
    bucket    = "tally-terraform-state"
    key       = "kubescryer-demo/platform"

    skip_credentials_validation = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_region_validation      = true
    skip_s3_checksum            = true
    region                      = "us-east-1"
  }
}

locals {
  ingress_ip = data.terraform_remote_state.platform.outputs.ingress_ip
}
