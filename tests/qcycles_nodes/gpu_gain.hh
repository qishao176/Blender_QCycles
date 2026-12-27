/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Windows sample only. No Direct3D dependency in Blender or the wire protocol. */
#pragma once
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#pragma comment(lib, "d3d11.lib")
#pragma comment(lib, "d3dcompiler.lib")

namespace gain {
using Microsoft::WRL::ComPtr;
using namespace qx_wire;

static uint32_t failure(HRESULT hr)
{
  return hr == E_OUTOFMEMORY ? GpuOom : ComputationFailed;
}

struct Device {
  ComPtr<ID3D11Device> device;
  ComPtr<ID3D11DeviceContext> context;
  ComPtr<ID3D11ComputeShader> shader;

  uint32_t initialize()
  {
    const D3D_FEATURE_LEVEL level = D3D_FEATURE_LEVEL_11_0;
    HRESULT hr = D3D11CreateDevice(nullptr,
                                   D3D_DRIVER_TYPE_HARDWARE,
                                   nullptr,
                                   0,
                                   &level,
                                   1,
                                   D3D11_SDK_VERSION,
                                   &device,
                                   nullptr,
                                   &context);
    if (FAILED(hr)) {
      return hr == DXGI_ERROR_UNSUPPORTED ? Unsupported : failure(hr);
    }
    static constexpr char code[] = R"(
      RWStructuredBuffer<float4> pixels : register(u0);
      cbuffer Params : register(b0) { float factor; uint count; };
      [numthreads(256, 1, 1)]
      void main(uint3 thread_id : SV_DispatchThreadID)
      {
        uint i = thread_id.x;
        if (i < count) {
          float4 p = pixels[i];
          pixels[i] = float4(p.rgb * factor, p.a);
        }
      })";
    ComPtr<ID3DBlob> binary;
    hr = D3DCompile(code, sizeof(code) - 1, nullptr, nullptr, nullptr, "main", "cs_5_0",
                    0, 0, &binary, nullptr);
    if (FAILED(hr)) {
      return ComputationFailed;
    }
    hr = device->CreateComputeShader(
        binary->GetBufferPointer(), binary->GetBufferSize(), nullptr, &shader);
    return FAILED(hr) ? failure(hr) : Ok;
  }

  uint32_t execute(const Task &task, const float *src, float *dst)
  {
    if (!shader) {
      const auto status = initialize();
      if (status != Ok) {
        return status;
      }
    }
    if (task.count == 0 || task.count > max_points ||
        task.count > uint64_t(D3D11_CS_DISPATCH_MAX_THREAD_GROUPS_PER_DIMENSION) * 256)
    {
      return Unsupported;
    }
    const UINT count = UINT(task.count);
    D3D11_BUFFER_DESC desc{};
    desc.ByteWidth = count * 16;
    desc.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
    desc.MiscFlags = D3D11_RESOURCE_MISC_BUFFER_STRUCTURED;
    desc.StructureByteStride = 16;
    D3D11_SUBRESOURCE_DATA data{src, 0, 0};
    ComPtr<ID3D11Buffer> pixels, readback, params;
    HRESULT hr = device->CreateBuffer(&desc, &data, &pixels);
    if (FAILED(hr)) {
      return failure(hr);
    }
    D3D11_UNORDERED_ACCESS_VIEW_DESC view{};
    view.ViewDimension = D3D11_UAV_DIMENSION_BUFFER;
    view.Buffer.NumElements = count;
    ComPtr<ID3D11UnorderedAccessView> uav;
    hr = device->CreateUnorderedAccessView(pixels.Get(), &view, &uav);
    if (FAILED(hr)) {
      return failure(hr);
    }
    desc = {};
    desc.ByteWidth = count * 16;
    desc.Usage = D3D11_USAGE_STAGING;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    hr = device->CreateBuffer(&desc, nullptr, &readback);
    if (FAILED(hr)) {
      return failure(hr);
    }
    struct Params {
      float factor;
      UINT count;
      UINT padding[2];
    } values{task.offset[0], count, {}};
    desc = {};
    desc.ByteWidth = sizeof(values);
    desc.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    data.pSysMem = &values;
    hr = device->CreateBuffer(&desc, &data, &params);
    if (FAILED(hr)) {
      return failure(hr);
    }
    context->CSSetShader(shader.Get(), nullptr, 0);
    context->CSSetConstantBuffers(0, 1, params.GetAddressOf());
    context->CSSetUnorderedAccessViews(0, 1, uav.GetAddressOf(), nullptr);
    context->Dispatch((count + 255) / 256, 1, 1);
    context->ClearState();
    context->CopyResource(readback.Get(), pixels.Get());
    D3D11_MAPPED_SUBRESOURCE mapping{};
    hr = context->Map(readback.Get(), 0, D3D11_MAP_READ, 0, &mapping);
    if (FAILED(hr)) {
      return failure(hr);
    }
    memcpy(dst, mapping.pData, size_t(count) * 16);
    context->Unmap(readback.Get(), 0);
    return Ok;
  }
};
}  // namespace gain
