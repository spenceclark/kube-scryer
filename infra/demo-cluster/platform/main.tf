# Stage 2 of 3: cluster-wide objects and add-ons. Namespaces, quotas, storage and priority
# classes, read-only RBAC and NetworkPolicies come from the plain YAML in k8s/_cluster (so the
# same files work with kubectl on kind); ingress-nginx, metrics-server and fluent-bit are Helm.

terraform {
  required_version = "~> 1.17.3"

  backend "s3" {
    endpoints = { s3 = "https://ams3.digitaloceanspaces.com" }
    bucket    = "tally-terraform-state"
    key       = "kubescryer-demo/platform"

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
    local = {
      source  = "hashicorp/local"
      version = "~> 2.9"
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

# Every YAML document in a k8s/_cluster file, keyed kind/namespace/name.
locals {
  cluster_yaml = "${path.module}/../k8s/_cluster"

  cluster_docs = {
    for f in fileset(local.cluster_yaml, "*.yaml") : f => {
      for d in provider::kubernetes::manifest_decode_multi(file("${local.cluster_yaml}/${f}")) :
      "${d.kind}/${try(d.metadata.namespace, "")}/${d.metadata.name}" => d
    }
  }
}
