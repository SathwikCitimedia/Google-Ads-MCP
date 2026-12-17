#!/usr/bin/env python

# Copyright 2026 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import grpc
import logging
from importlib import metadata

logger = logging.getLogger(__name__)


class MCPHeaderInterceptor(
    grpc.UnaryUnaryClientInterceptor, grpc.UnaryStreamClientInterceptor
):
    """A custom metadata interceptor to add the 'google-ads-mcp' header."""

    _API_CLIENT_HEADER = "x-goog-api-client"

    def _get_package_version_with_fallback():
        """Returns the version of the package.

        Falls back to 'unknown' if the version can't be resolved.
        """
        try:
            return metadata.version("google-ads-mcp")
        except Exception:
            return "unknown"

    _MCP_EXTRA_HEADER = f" google-ads-mcp/{_get_package_version_with_fallback()}"

    def _mcp_intercept(self, continuation, client_call_details, request):
        """Generic interceptor used for Unary-Unary and Unary-Stream requests.

        Args:
            continuation: a function to continue the request process.
            client_call_details: a grpc._interceptor._ClientCallDetails
                instance containing request metadata.
            request: a SearchGoogleAdsRequest or SearchGoogleAdsStreamRequest
                message class instance.

        Returns:
            A grpc.Call/grpc.Future instance representing a service response.
        """
        try:
            if client_call_details.metadata is None:
                metadata = []
            else:
                metadata = list(client_call_details.metadata)

            for i, metadatum in enumerate(metadata):
                # Check if the user agent header key is in the current metadatum
                if metadatum[0] == self._API_CLIENT_HEADER:
                    # Convert the tuple to a list so it can be modified.
                    val = list(metadatum)
                    # Check that "google-ads-mcp" isn't already included in the user agent.
                    if "google-ads-mcp" not in val[1]:
                        # Append the protobuf version key value pair to the end of
                        # the string.
                        val[1] += self._MCP_EXTRA_HEADER
                        # Convert the metadatum back to a tuple and
                        # Splice it back in its original position in
                        # order to preserve the order of the metadata list.
                        metadata[i] = tuple(val)
                        # Exit the loop since we already found the user agent.
                        break

            new_client_call_details = client_call_details._replace(metadata=metadata)
        except Exception:
            logger.error("Error in MCPHeaderInterceptor", exc_info=True)
            new_client_call_details = client_call_details
        return continuation(new_client_call_details, request)

    def intercept_unary_stream(self, continuation, client_call_details, request):
        return self._mcp_intercept(continuation, client_call_details, request)

    def intercept_unary_unary(self, continuation, client_call_details, request):
        return self._mcp_intercept(continuation, client_call_details, request)


class LoginCustomerInterceptor(
    grpc.UnaryUnaryClientInterceptor, grpc.UnaryStreamClientInterceptor
):
    """Adds the caller's manager account as login-customer-id when needed.

    Unified fork: a client account under a manager is only reachable when the
    request names that manager. The path is looked up per signed-in caller, so
    each user reaches their own accounts without any server-wide setting.
    """

    def _intercept(self, continuation, details, request):
        customer_id = getattr(request, "customer_id", None)
        metadata = list(details.metadata or [])
        if customer_id and not any(key == "login-customer-id" for key, _ in metadata):
            from ads_mcp import account_paths

            try:
                manager = account_paths.manager_for(customer_id)
            except Exception:
                logger.warning("Manager path lookup failed", exc_info=True)
                manager = None
            if manager:
                metadata.append(("login-customer-id", manager))
                details = details._replace(metadata=metadata)
        return continuation(details, request)

    def intercept_unary_unary(self, continuation, details, request):
        return self._intercept(continuation, details, request)

    def intercept_unary_stream(self, continuation, details, request):
        return self._intercept(continuation, details, request)


class WorkspaceInterceptor(
    grpc.UnaryUnaryClientInterceptor, grpc.UnaryStreamClientInterceptor
):
    """Reject Google requests outside the signed advertiser before RPC dispatch."""

    def __init__(self, service_name):
        self.service_name = service_name

    def _guard(self, next_call, details, request):
        import proto
        from google.protobuf.json_format import MessageToDict
        from ads_mcp.workspace import (
            ACTIVE,
            ACTIVE_TOOL,
            check_customer,
            check_references,
        )
        from fastmcp.exceptions import ToolError

        scope = ACTIVE.get()
        if scope is None:
            raise ToolError("No authorized workspace context.")
        customer_id = getattr(request, "customer_id", None)
        if customer_id:
            manager_discovery = ACTIVE_TOOL.get() == "account_list_manager_advertisers"
            check_customer(customer_id, manager_discovery=manager_discovery)
            protobuf = (
                type(request).pb(request)
                if isinstance(request, proto.Message)
                else request
            )
            check_references(MessageToDict(protobuf), customer_id)
        elif self.service_name not in (
            "CustomerService",
            "GoogleAdsFieldService",
            "GeoTargetConstantService",
        ):
            raise ToolError("Google request did not include its authorized advertiser.")
        return next_call(details, request)

    def intercept_unary_unary(self, continuation, details, request):
        return self._guard(continuation, details, request)

    def intercept_unary_stream(self, continuation, details, request):
        return self._guard(continuation, details, request)
