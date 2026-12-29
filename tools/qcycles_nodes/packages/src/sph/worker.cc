// SPDX-License-Identifier: GPL-3.0-or-later
#define NOMINMAX
#include <windows.h>
#include <omp.h>
#include <algorithm>
#include <cmath>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include "QX_wire.hh"
#include "SPlisHSPlasH/Simulation.h"
#include "SPlisHSPlasH/StaticRigidBody.h"
#include "SPlisHSPlasH/BoundaryModel_Akinci2012.h"
#include "SPlisHSPlasH/TimeManager.h"
#include "SPlisHSPlasH/TimeStep.h"
#include "SPlisHSPlasH/Pressure/WCSPH/TimeStepWCSPH.h"

#include "Utilities/Counting.h"
#include "Utilities/Timing.h"
#include "Utilities/Logger.h"
INIT_LOGGING
INIT_TIMING
INIT_COUNTING

using namespace qx_wire;
using namespace SPH;
constexpr char key[] = "qx_sph@0.1.0";

static void require(bool ok, const char *message) {
  if (!ok) throw std::runtime_error(message);
}
struct Map {
  void *data;
  Map(uint64_t value, DWORD access, size_t length) {
    HANDLE h = HANDLE(uintptr_t(value));
    data = MapViewOfFile(h, access, 0, 0, length);
    CloseHandle(h);
  }
  ~Map() { if (data) UnmapViewOfFile(data); }
};
static void advance(float *p, unsigned n, float elapsed, float radius, float max_dt) {
  require(elapsed >= 0 && elapsed <= 4 && radius >= .005f && radius <= .5f &&
          max_dt >= 1e-5f && max_dt <= .005f, "CHECK_TIME_RADIUS_OR_SUBSTEP");
  const int steps = int(std::ceil(std::max(0., double(elapsed) / max_dt - .0005)));
  require(steps <= 5000 && uint64_t(steps) * n <= 10000000, "REPLAY_BUDGET");
  float *v = p + 3*n, *rho = v + 3*n, *wall = rho + n, *field = wall + n;
  std::vector<Vector3r> x, vel, boundary, acceleration;
  std::vector<unsigned> slots;
  for (unsigned i=0; i<n; ++i) {
    Vector3r pos(p+3*i);
    require(pos.cwiseAbs().maxCoeff() <= 1000 && (wall[i] == 0 || wall[i] == 1), "CHECK_INPUT");
    if (wall[i]) {
      boundary.push_back(pos);
    } else {
      slots.push_back(i);
      x.push_back(pos);
      vel.emplace_back(v+3*i);
      acceleration.emplace_back(field+3*i);
      require(vel.back().norm() < 100 && acceleration.back().norm() <= 200, "EXCESS_SPEED_OR_FIELD");
    }
  }
  if (x.empty()) return;
  // New library state per request. No simulation time or neighbor data can leak
  // between two nodes, two objects or two evaluations of the same frame.
  std::unique_ptr<Simulation> sim(Simulation::getCurrent());
  sim->init(radius, false);
  sim->setBoundaryHandlingMethod(BoundaryHandlingMethods::Akinci2012);
  sim->setValue<bool>(Simulation::ENABLE_Z_SORT, false);
  sim->setValue<int>(Simulation::CFL_METHOD, Simulation::ENUM_CFL_NONE);
  Vector3r gravity = Vector3r::Zero();
  sim->setVecValue<Real>(Simulation::GRAVITATION, gravity.data());
  std::vector<unsigned> model_ids(x.size(),0);
  sim->addFluidModel("Water",unsigned(x.size()),x.data(),vel.data(),model_ids.data(),0);
  sim->setSimulationMethod(int(SimulationMethods::WCSPH));
  sim->getTimeStep()->setValue<Real>(TimeStepWCSPH::STIFFNESS, 35000.f);
  FluidModel *fluid = sim->getFluidModel(0);
  BoundaryModel_Akinci2012 *bm = nullptr;
  if (!boundary.empty()) {
    bm = new BoundaryModel_Akinci2012();
    auto *body = new StaticRigidBody();
    body->setPosition(Vector3r::Zero());
    body->setRotation(Quaternionr::Identity());
    bm->initModel(body, unsigned(boundary.size()), boundary.data());
    sim->addBoundaryModel(bm);
  }
  sim->setSimulationInitialized(true);
  if (bm) {
    bm->deferredInit();
    sim->updateBoundaryVolume();
  }
  TimeManager *time = TimeManager::getCurrent();
  const Real dt = steps ? elapsed / steps : max_dt;
  time->setTimeStepSize(dt);
  for (int k=0; k<steps; ++k) {
    for (unsigned i=0; i<x.size(); ++i) {
      fluid->getVelocity(i) += dt * acceleration[i];
    }
    sim->getTimeStep()->step();
    for (unsigned i=0; i<x.size(); ++i) {
      require(fluid->getPosition(i).allFinite() && fluid->getVelocity(i).norm() < 100,
              "UNSTABLE_REDUCE_TIMESTEP");
    }
  }
  sim->performNeighborhoodSearch();
  sim->getTimeStep()->computeDensities(0);
  for (unsigned i=0; i<x.size(); ++i) {
    const unsigned j=slots[i];
    require(fluid->getParticleId(i)==i, "ORDER_CHANGED");
    memcpy(p+3*j,fluid->getPosition(i).data(),12);
    memcpy(v+3*j,fluid->getVelocity(i).data(),12);
    rho[j]=fluid->getDensity(i);
  }
}

static void process(const Task &t, Reply &r) {
  require(t.header.opcode==MeshBatch && t.header.reserved==MeshPoint &&
          t.count && t.count<=50000 && t.column==12 && t.reserved==12 &&
          !t.source_size && (!strcmp(t.effect,"step") || !strcmp(t.effect,"flow") || !strcmp(t.effect,"replay")), "USE_SPH_GROUP");
  const unsigned n=unsigned(t.count);
  const size_t bytes=48*n;
  Map src(t.input,FILE_MAP_READ,sizeof(MeshSchema)+bytes+n);
  Map dst(t.output,FILE_MAP_WRITE,bytes);
  require(src.data && dst.data,"MAP_FAILED");
  auto &schema=*static_cast<const MeshSchema *>(src.data);
  const auto shape=mesh_shape(schema);
  require(schema.domain==MeshPoint && schema.columns==5 && shape.input==12 && shape.output==12,
          "BAD_LAYOUT");
  const char *names[]={"sph_velocity","sph_density","sph_wall","sph_accel","sph_interval"};
  for (unsigned i=0;i<5;++i)
    require(!strcmp(schema.bindings[i].name,names[i]) &&
            schema.bindings[i].width==((i==0 || i==3)?3:1),"BAD_BINDINGS");
  const auto *selection=reinterpret_cast<const unsigned char *>(&schema+1)+bytes;
  require(!memchr(selection,0,n),"USE_ALL_PARTICLES");
  memcpy(dst.data,&schema+1,bytes);
  auto *p=static_cast<float *>(dst.data);
  const float elapsed=t.offset[0], radius=t.offset[1], h=t.offset[2];
  if (!strcmp(t.effect,"step") || !strcmp(t.effect,"flow")) {
    advance(p,n,elapsed,radius,h);
  } else {
    // Rebuild at exactly the same frame boundaries as the native step graph.
    // No state is shared with a failed evaluation or another object.
    const float interval=p[11*n];
    require(interval>=.001f && interval<=1.f && elapsed>=0 && elapsed<=4 &&
            h>=1.e-5f && h<=.005f,"CHECK_REPLAY_TIME");
    const double frames=double(elapsed)/interval;
    const double rounded=std::round(frames);
    const double target=std::abs(frames-rounded)<.0001 ? rounded : frames;
    const unsigned whole=unsigned(target);
    const float tail=float((target-whole)*interval);
    require(whole<=250 && (whole+1.)*std::ceil(double(interval)/h)*n<=10000000,
            "REPLAY_BUDGET");
    for (unsigned i=0;i<whole;++i) advance(p,n,interval,radius,h);
    if (!whole || tail>0) advance(p,n,tail,radius,h);
  }
  r.access=2; r.format=MeshColumns; r.stride=48; r.count=n; r.bytes=bytes;
}
int wmain(int argc,wchar_t **argv) {
  SetErrorMode(SEM_FAILCRITICALERRORS|SEM_NOGPFAULTERRORBOX|SEM_NOOPENFILEERRORBOX);
  omp_set_dynamic(0);
  omp_set_num_threads(1);
  if (argc==2 && !wcscmp(argv[1],L"--check")) {
    for (unsigned walls : {0u,1u,1u}) {
      unsigned n=1+walls*225;
      std::vector<float> p(11*n);
      p[2]=.13f;
      p[8*n+2]=-9.81f;
      for (unsigned i=1;i<n;++i) {
        p[3*i]=(int((i-1)%15)-7)*.04f; p[3*i+1]=(int((i-1)/15)-7)*.04f;
        p[7*n+i]=1;
      }
      advance(p.data(),n,.25f,.025f,1.f/1200);
      printf("wall=%u z=%g vz=%g rho=%g\n",walls,p[2],p[3*n+2],p[6*n]); fflush(stdout);
    }
    return 0;
  }
  if (argc<5) return 1;
  auto handle=[&](int i){return HANDLE(uintptr_t(wcstoull(argv[i],nullptr,10)));};
  for(int i=1;i<=4;++i) if(!SetHandleInformation(handle(i),HANDLE_FLAG_INHERIT,0))return 2;
  auto *t=static_cast<const Task *>(MapViewOfFile(handle(1),FILE_MAP_READ,0,0,sizeof(Task)));
  auto *out=static_cast<Reply *>(MapViewOfFile(handle(2),FILE_MAP_WRITE,0,0,sizeof(Reply)));
  if(!t || !out)return 3;
  uint64_t generation=0;
  while(WaitForSingleObject(handle(3),INFINITE)==WAIT_OBJECT_0) {
    if(t->header.signature!=magic || t->header.protocol!=version ||
       strncmp(t->package,key,sizeof(t->package)) || !memchr(t->effect,0,sizeof(t->effect)))return 4;
    Reply r{}; r.header=t->header; memcpy(r.package,t->package,sizeof(r.package));
    if (!generation && t->header.opcode==Hello) generation=t->header.generation;
    else if(generation && generation==t->header.generation) {
      try {process(*t,r);}
      catch(const std::bad_alloc &) {r.status=CpuOom;}
      catch(const std::exception &e) {
        r.status=ComputationFailed;
        snprintf(r.diagnostic,sizeof(r.diagnostic),"%.215s",e.what());
      }
      catch(...) {r.status=ComputationFailed;}
    } else return 5;
    *out=r;
    if(!SetEvent(handle(4)))return 6;
  }
  return 0;
}
